"""Exercise control ownership, worker state and safe recovery without models."""
import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import server


class VaultIngestControlTests(unittest.TestCase):
    def test_saved_completion_remains_visible_with_new_inbox_work(self):
        saved = {"job_id": "saved", "action": "ingest", "state": "complete",
                 "result": {"currently_queued": ["new.md"]}}
        with patch.object(server.VAULT_STATUS_STORE, "read", return_value=saved), \
             patch.object(server, "JOBS", {}), patch.object(server, "SESSIONS", {"session": {"jobs": set()}}):
            restored = server._attach_saved_vault_job("session")
            self.assertEqual(restored["state"], "complete")
            self.assertEqual(restored["result"]["currently_queued"], ["new.md"])

    def test_recovery_prefers_full_checkpoint_when_plan_contains_only_its_pending_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "Inbox").mkdir()
            data = root / "00_System/Data/vault-v2/daily"
            old_run = data / "20261207T082428Z"
            remainder_run = data / "20261207T110935Z"
            old_run.mkdir(parents=True)
            remainder_run.mkdir(parents=True)
            records = []
            for name in ("a.md", "b.md", "c.md"):
                text = f"Source {name}\n"
                (root / "Inbox" / name).write_text(text, encoding="utf-8")
                canonical = "\n".join(line.rstrip() for line in text.split("\n")).rstrip()
                digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
                records.append({
                    "relative_path": f"Inbox/{name}",
                    "stable_source_id": f"source:{name}",
                    "canonical_content_sha256": digest,
                })

            def save_run(directory, run_records, completed_ids):
                source_ids = [row["stable_source_id"] for row in run_records]
                (directory / "source-manifest.json").write_text(json.dumps({"records": run_records}), encoding="utf-8")
                state = {
                    "completed": {source_id: {"outcome": {"status": "accepted"}}
                                  for source_id in completed_ids},
                    "integrated_paths": {}, "retry_failed_records": True,
                    "updated_at": "2026-12-07T10:57:17Z", "source_ids": source_ids,
                }
                (directory / "state.json").write_text(json.dumps(state), encoding="utf-8")

            save_run(old_run, records, ["source:a.md", "source:b.md"])
            save_run(remainder_run, [records[2]], [])
            plan = {
                "selected_count": 1,
                "sources": [{"stable_source_id": records[2]["stable_source_id"],
                             "canonical_content_sha256": records[2]["canonical_content_sha256"]}],
            }
            with patch.object(server, "VAULT_ROOT", root), patch.object(server, "_vault_current_ingest_plan", return_value=plan):
                self.assertEqual(server._vault_ingest_recovery(), old_run)

    def test_closing_active_ingest_requests_checkpoint_and_keeps_lease_owner(self):
        class ActiveProcess:
            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            control_path = root / "job.control.json"
            process = ActiveProcess()
            job = {"session_id": "owner", "action": "ingest", "state": "running",
                   "process": process, "control_path": control_path, "controllable": True}
            session = {"surface": "knowledge-vault", "jobs": {"job"}, "host_gpu_lease_id": "held-lease"}
            sessions = {"owner": session}
            with patch.object(server, "JOBS", {"job": job}), patch.object(server, "SESSIONS", sessions), \
                 patch.object(server.subprocess, "Popen", ActiveProcess), \
                 patch.object(server, "OLLAMA_REQUEST_TIMEOUT_SECONDS", -30), \
                 patch.object(server, "_terminate_process") as terminate, \
                 patch.object(server, "host_release_gpu_lease") as release:
                self.assertFalse(server._close_session("owner"))
            self.assertEqual(json.loads(control_path.read_text(encoding="utf-8"))["command"], "stop")
            self.assertTrue(session["closing"])
            self.assertIn("owner", sessions)
            terminate.assert_not_called()
            release.assert_not_called()

    def test_controlled_ingest_is_not_killed_by_elapsed_batch_timeout(self):
        for action in ("ingest", "full_rebuild"):
            with patch.object(server, "JOBS", {"job": {"action": action, "controllable": True}}), \
                    patch.object(server.time, "sleep") as sleep, \
                    patch.object(server, "_terminate_process") as terminate:
                server._timeout_job("job")
                sleep.assert_not_called()
                terminate.assert_not_called()

    def test_pause_resume_stop_and_terminal_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "control.json"
            status_path = Path(str(path) + ".status.json")
            worker = Mock()
            worker.poll.return_value = None
            job = {"session_id": "owner", "action": "ingest", "state": "running", "process": worker,
                   "control_path": path, "control_status_path": status_path, "controllable": True}
            with patch.object(server, "JOBS", {"job": job}):
                with self.assertRaises(RuntimeError):
                    server.control_vault_action("other", "job", "stop")
                for command, stored in (("pause", "pause"), ("resume", "run"), ("stop", "stop")):
                    result = server.control_vault_action("owner", "job", command)
                    self.assertTrue(result["ok"])
                    self.assertEqual(json.loads(path.read_text())["command"], stored)
                status_path.write_text(json.dumps({"state": "paused", "run_dir": str(root), "controllable": True}))
                self.assertEqual(server.job_payload("job")["state"], "paused")
                self.assertNotIn("control_path", server.job_payload("job"))
                job["state"] = "error"
                status_path.write_text(json.dumps({"state": "stopped", "run_dir": str(root), "controllable": True}))
                self.assertEqual(server.job_payload("job")["state"], "stopped")

    def test_stopped_resume_restarts_only_its_saved_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / "00_System/Data/vault-v2/daily-current"
            run.mkdir(parents=True)
            status = root / "status.json"
            status.write_text(json.dumps({"state": "stopped", "run_dir": str(run)}))
            worker = Mock()
            worker.poll.return_value = 76
            job = {"session_id": "owner", "action": "ingest", "state": "error", "process": worker,
                   "control_path": root / "command.json", "control_status_path": status}
            with patch.object(server, "VAULT_ROOT", root), patch.object(server, "JOBS", {"job": job}), \
                    patch.object(server, "start_vault_action", return_value="resumed") as start:
                self.assertEqual(server.control_vault_action("owner", "job", "resume")["job_id"], "resumed")
                start.assert_called_once_with("owner", "ingest", resume_run=run)


if __name__ == "__main__":
    unittest.main()
