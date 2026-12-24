"""Backend-owned Vault job reattachment and persisted restart recovery."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server


class VaultReattachTests(unittest.TestCase):
    def test_fresh_browser_reattaches_owner_without_model_preflight(self):
        session = {"surface": "knowledge-vault", "jobs": {"live"}, "last_seen": 0,
                   "gpu_entry": {"ingestion_model": "gpt-oss:20b"}}
        job = {"session_id": "owner", "action": "ingest", "controllable": True,
               "state": "running", "started": 10, "output": "Segment 224"}
        handler = object.__new__(server.AriadneHandler)
        handler.path = "/api/session/start"
        handler.headers = {"Origin": server.PUBLIC_ORIGIN, "Sec-Fetch-Site": "same-origin"}
        handler.workspace_request = Mock(return_value=False)
        handler.read_json = Mock(return_value={"surface": "knowledge-vault"})
        handler.send_json = Mock()
        with patch.object(server, "SESSIONS", {"owner": session}), \
             patch.object(server, "JOBS", {"live": job}), \
             patch.object(server, "vault_gpu_entry_preflight") as preflight, \
             patch("news_sync_api.handle_post", return_value=False):
            handler.do_POST()
            preflight.assert_not_called()
            payload = handler.send_json.call_args.args[0]
            self.assertEqual(payload["session_id"], "owner")
            self.assertEqual(payload["job"]["job_id"], "live")
            self.assertTrue(payload["reattached"])
            self.assertEqual(payload["job"]["output"], "Segment 224")
            handler.headers = {"Origin": "https://foreign.invalid"}
            handler.do_POST()
            self.assertEqual(handler.send_json.call_args.args[1], 403)

    def test_restart_recovers_durable_status_and_exact_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "jobs"
            runtime.mkdir()
            run = root / "00_System/Data/vault-v2/daily/20261217T144539Z"
            run.mkdir(parents=True)
            (run / "state.json").write_text("{}")
            (run / "source-manifest.json").write_text("{}")
            status = runtime / "last.control.json.status.json"
            status.write_text(json.dumps({"state":"running", "run_dir":str(run),
                                          "source":"Inbox/example.md", "segment":224,"segments":286}))
            sessions = {"new": {"surface": "knowledge-vault", "jobs":set(), "last_seen":time.monotonic()}}
            with patch.object(server, "VAULT_ROOT", root), patch.object(server, "VAULT_JOB_ROOT", runtime), \
                 patch.object(server, "VAULT_STATUS_STORE", server.VaultStatusStore(runtime / "latest-operation.json")), \
                 patch.object(server, "SESSIONS", sessions), patch.object(server, "JOBS", {}):
                summary = server.vault_session_status()["activity"]
                self.assertEqual(summary["state"], "interrupted")
                self.assertNotIn("run_dir", summary)
                self.assertNotIn("session_id", summary)
                job = server._attach_saved_vault_job("new")
                self.assertEqual(job["state"], "interrupted")
                self.assertEqual(job["segment"], 224)
                self.assertEqual(job["job_id"], "last")
                with patch.object(server, "start_vault_action", return_value="next") as start:
                    with self.assertRaises(RuntimeError):
                        server.control_vault_action("wrong", "last", "resume")
                    self.assertEqual(server.control_vault_action("new", "last", "resume")["job_id"], "next")
                    start.assert_called_once_with("new", "ingest", resume_run=run)

    def test_expired_browser_does_not_close_running_or_paused_ingest(self):
        session = {"surface":"knowledge-vault", "jobs":{"job"}, "last_seen":0}
        job = {"session_id":"owner", "action":"ingest", "state":"running"}
        with patch.object(server, "SESSIONS", {"owner":session}), patch.object(server,"JOBS",{"job":job}), \
             patch.object(server, "_close_session") as close:
            server._expire_sessions()
            close.assert_not_called()

    def test_duplicate_run_is_rejected(self):
        session = {"surface":"knowledge-vault", "jobs":{"job"}, "last_seen":0}
        job = {"session_id":"owner", "action":"ingest", "state":"running"}
        with patch.object(server, "SESSIONS", {"owner":session}), patch.object(server,"JOBS",{"job":job}):
            with self.assertRaisesRegex(RuntimeError, "already active"):
                server.start_vault_action("owner", "ingest")


if __name__ == "__main__":
    unittest.main()
