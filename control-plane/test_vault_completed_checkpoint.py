import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server


class CompletedCheckpointTests(unittest.TestCase):
    def test_completed_run_supersedes_only_its_own_interrupted_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "00_System/Data/vault-v2/daily/finished"
            other = run.parent / "unfinished"
            run.mkdir(parents=True)
            other.mkdir()
            (root / "Inbox").mkdir()
            records = [{"stable_source_id": "one"}]
            completed = {"one": {"record": {"relative_path": "Inbox/one.md"},
                                 "outcome": {"status": "accepted"}}}
            embedding = {"failure_count": 0}
            files = {
                "state.json": {"integration_complete": True, "completed": completed},
                "source-manifest.json": {"records": records},
                "embedding-update.json": embedding,
                "completion-report.json": {"total_records": 1, "outcome_counts": {"accepted": 1},
                                           "embedding_update": embedding},
            }
            for name, value in files.items():
                (run / name).write_text(json.dumps(value), encoding="utf-8")
            jobs = {
                "old": {"action": "ingest", "state": "interrupted", "run_dir": str(run),
                        "saved_checkpoint": True, "session_id": "owner"},
                "other": {"action": "ingest", "state": "interrupted", "run_dir": str(other),
                          "saved_checkpoint": True, "session_id": "owner"},
            }
            with patch.multiple(server, VAULT_ROOT=root, JOBS=jobs, OPERATIONAL_JOBS=[],
                                OPERATIONAL_OBSERVED="", OPERATIONAL_UPDATED=0,
                                OPERATIONAL_REFRESHING=True):
                self.assertEqual(server.job_payload("old")["state"], "complete")
                self.assertFalse(server.job_payload("old")["controllable"])
                self.assertEqual(server.job_payload("other")["state"], "interrupted")
                with self.assertRaisesRegex(RuntimeError, "already complete"):
                    server.control_vault_action("owner", "old", "resume")
                server._refresh_operational_jobs()
                states = {row["job_id"]: row["state"] for row in server.OPERATIONAL_JOBS}
                self.assertEqual(states, {"old": "complete", "other": "interrupted"})

    def test_incomplete_or_invalid_report_does_not_hide_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "00_System/Data/vault-v2/daily/incomplete"
            run.mkdir(parents=True)
            (run / "completion-report.json").write_text("{}")
            with patch.object(server, "VAULT_ROOT", root):
                self.assertIsNone(server._completed_vault_checkpoint(
                    {"action": "ingest", "run_dir": str(run)}))


if __name__ == "__main__":
    unittest.main()
