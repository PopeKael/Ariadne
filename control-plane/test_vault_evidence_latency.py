import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import server
import vault_config


class VaultEvidenceLatencyTests(unittest.TestCase):
    def test_count_worker_reads_an_index_in_a_separate_process(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(vault_config, "_SNAPSHOTS", {}), \
             patch.object(vault_config, "_SNAPSHOT_RUNNING", set()), \
             patch.object(vault_config, "_SNAPSHOT_FAILURES", {}):
            root = Path(temporary)
            data = root / "00_System" / "Data"
            data.mkdir(parents=True)
            (data.parent / "library.json").write_text('[{},{}]', encoding="utf-8")
            (data / "embedding-index.json").write_text(json.dumps({
                "updated_at": 123, "entries": {"a": {"path": "one"}, "b": {"path": "one"}},
                "failures": {},
            }), encoding="utf-8")
            vault_config._refresh_counts_snapshot(root, vault_config._count_signature(root))
            result = vault_config.vault_counts_snapshot(root)
            self.assertEqual(result["snapshot_state"], "ready")
            self.assertEqual(result["catalogue_records"], 2)
            self.assertEqual(result["embedding_chunks"], 2)
            self.assertEqual(result["embedding_documents"], 1)

    def test_activity_reads_only_index_header(self):
        with tempfile.TemporaryDirectory() as temporary:
            system = Path(temporary)
            index = system / "Data" / "embedding-index.json"
            index.parent.mkdir()
            index.write_bytes(b'{"updated_at":1234567890.5,"entries":"' + b"x" * 1000000 + b'"}')
            with patch.object(server, "VAULT_SYSTEM", system), \
                 patch.object(Path, "read_text", side_effect=AssertionError("full index read")):
                result = server.vault_activity_status()
            self.assertEqual(result["last_known_ingest_rebuild"], "1234567890.5")

    def test_slow_count_worker_never_blocks_snapshot_or_duplicates(self):
        entered, release = threading.Event(), threading.Event()

        def slow_worker(*args, **kwargs):
            entered.set()
            release.wait(5)
            return SimpleNamespace(stdout=json.dumps({"embedding_chunks": 7, "embedding_updated_at": 123}))

        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(vault_config, "_SNAPSHOTS", {}), \
             patch.object(vault_config, "_SNAPSHOT_RUNNING", set()), \
             patch.object(vault_config, "_SNAPSHOT_FAILURES", {}), \
             patch.object(vault_config.subprocess, "run", side_effect=slow_worker) as run:
            root = Path(temporary)
            try:
                started = time.monotonic()
                first = vault_config.vault_counts_snapshot(root)
                self.assertLess(time.monotonic() - started, 1)
                self.assertTrue(entered.wait(2))
                self.assertEqual(first["snapshot_state"], "refreshing")
                self.assertEqual(vault_config.vault_counts_snapshot(root)["snapshot_state"], "refreshing")
                run.assert_called_once()
            finally:
                release.set()
                deadline = time.monotonic() + 3
                while root in vault_config._SNAPSHOT_RUNNING and time.monotonic() < deadline:
                    time.sleep(0.01)
            result = vault_config.vault_counts_snapshot(root)
            self.assertEqual(result["snapshot_state"], "ready")
            self.assertEqual(result["embedding_chunks"], 7)


if __name__ == "__main__":
    unittest.main()
