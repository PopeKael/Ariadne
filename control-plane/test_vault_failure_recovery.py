import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server


class VaultFailureRecoveryTests(unittest.TestCase):
    def test_failed_publication_can_resume_exact_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / "00_System/Data/vault-v2/daily/run"
            run.mkdir(parents=True)
            (run / "source-manifest.json").write_text(json.dumps({"records": [
                {"stable_source_id": "a"}, {"stable_source_id": "b"}]}))
            (run / "state.json").write_text(json.dumps({"integration_complete": True,
                "completed": {"a": {"outcome": {"status": "accepted"}},
                              "b": {"outcome": {"status": "manual_review"}}}}))
            job = {"action": "ingest", "state": "error", "job_id": "job", "run_dir": str(run),
                   "saved_checkpoint": True, "output": "RuntimeError: Incremental embedding update not published: 32 chunk(s) failed"}
            with patch.object(server, "VAULT_ROOT", root), patch.object(server, "VAULT_JOB_ROOT", root), \
                 patch.dict(server.JOBS, {"job": {**job, "session_id": "owner"}}, clear=True):
                recovery = server._vault_failure_recovery(job)
                self.assertEqual(recovery["outcomes"], {"accepted": 1, "manual_review": 1})
                self.assertIn("previous search index is unchanged", recovery["explanation"])
                with patch.object(server, "start_vault_action", return_value="next") as start:
                    self.assertEqual(server.control_vault_action("owner", "job", "resume")["job_id"], "next")
                    start.assert_called_once_with("owner", "ingest", resume_run=run.resolve())
                self.assertIsNone(server._vault_failure_recovery({**job, "run_dir": str(root)}))


if __name__ == "__main__":
    unittest.main()
