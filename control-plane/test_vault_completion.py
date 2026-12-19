"""Exercise the daily worker's common finalisation and read-only result recovery."""
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import server

sys.path.insert(0, str(server.VAULT_ROOT / "00_System"))
import daily_rebuild_ingest as daily
from vault_rebuild import source_record


class VaultCompletionTests(unittest.TestCase):
    def test_uninterrupted_and_resumed_share_finalisation(self):
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                root = Path(tmp)
                (root / "Inbox").mkdir()
                records = []
                for n in range(2):
                    path = root / f"Inbox/{n}.md"
                    path.write_text(f"Distinct source {n} with useful evidence.", encoding="utf-8")
                    records.append(source_record(root, "Inbox", path))
                manifest = {"records": records, "validation": {"unreadable_count": 0},
                            "deduplication": {"resolved_conflict_count": 0, "decisions": []}}
                stack.enter_context(patch.object(daily, "inbox_manifest", return_value=manifest))
                stack.enter_context(patch.object(daily, "verify_model_available"))
                stack.enter_context(patch.object(daily, "load_domains", return_value=[]))
                stack.enter_context(patch.object(daily, "chunk_records", return_value=[]))
                stack.enter_context(patch.object(server, "VAULT_ROOT", root))
                calls = []

                def model(_root, record, _domains):
                    calls.append(record["stable_source_id"])
                    if interrupt and len(calls) == 1:
                        daily.request_control(root / "Logs/vault-v2-control.json", "stop")
                    status = "accepted" if record == records[0] else "manual_review"
                    return {"status": status, "reason": None}, {}

                def integrate(*args, **kwargs):
                    (root / "Processed").mkdir()
                    for record in records:
                        (root / record["relative_path"]).rename(root / "Processed" / Path(record["relative_path"]).name)
                    report = root / daily.REPORT_REL / "daily-movement.json"
                    report.parent.mkdir(parents=True, exist_ok=True)
                    report.write_text(json.dumps([
                        {"stable_source_id": record["stable_source_id"],
                         "new_path": "Processed/" + Path(record["relative_path"]).name}
                        for record in records
                    ]), encoding="utf-8")

                embedding = {"model": "nomic-embed-text", "dimensions": 768, "chunks": 2,
                             "failed": 0, "failure_count": 0}
                stack.enter_context(patch.object(daily, "run_record", side_effect=model))
                integration = stack.enter_context(patch.object(daily.subprocess, "run", side_effect=integrate))
                index = stack.enter_context(patch.object(daily, "build_index", return_value=embedding))
                with patch.object(sys, "argv", ["daily", "--vault", str(root)]):
                    code = daily.main()
                output = root / daily.DATA_REL / "daily-current"
                if interrupt:
                    self.assertEqual(code, 76)
                    with patch.object(sys, "argv", ["daily", "--vault", str(root), "--resume", str(output)]):
                        code = daily.main()
                self.assertEqual(code, 0)
                self.assertEqual(json.loads((output / "state.json").read_text(encoding="utf-8"))["run_status"], "complete")
                self.assertEqual(len(calls), len(set(calls)))
                integration.assert_called_once()
                index.assert_called_once()
                with patch.object(sys, "argv", ["daily", "--vault", str(root), "--resume", str(output)]):
                    self.assertEqual(daily.main(), 0)
                index.assert_called_once()
                integration.assert_called_once()
                result = server._vault_completion_result(output)
                self.assertEqual(result["accepted"], 1)
                self.assertEqual(result["manual_review"], 1)
                self.assertEqual(result["embedding_update"], embedding)
                self.assertEqual(len(result["manual_review_items"]), 1)
                # Reading the result never invokes the worker or index.
                self.assertEqual(server._vault_completion_result(output), result)
                index.assert_called_once()
                receipt = {"verified": True, "models": ["gpt-oss:20b", "nomic-embed-text"]}
                (output / "resource-release.json").write_text(json.dumps(receipt), encoding="utf-8")
                self.assertEqual(server._vault_completion_result(output)["resource_release"], receipt)
                (output / "embedding-update.json").write_text('{"failure_count": 1}', encoding="utf-8")
                self.assertIsNone(server._vault_completion_result(output))


if __name__ == "__main__":
    unittest.main()
