import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from vault_operation_status import VaultStatusStore, presentation
import server


class VaultOperationStatusTests(unittest.TestCase):
    def test_lifecycle_and_terminal_cues(self):
        cases = [
            ("starting", "", "loading_model", "Preparing"),
            ("running", "", "reading", "Extracting"),
            ("running", "integration", "cross_referencing", "Updating"),
            ("running", "embeddings", "working", "Updating the semantic"),
            ("verifying", "", "working", "Verifying"),
            ("releasing", "", "working", "Releasing"),
            ("pausing", "", "waiting", "Saving"),
            ("paused", "", "waiting", "checkpoint"),
            ("stopped", "", "warning", "checkpoint"),
            ("error", "", "error", "Review"),
        ]
        for state, stage, avatar, text in cases:
            with self.subTest(state=state, stage=stage):
                view = presentation(dict(action="ingest", state=state, stage=stage))
                self.assertEqual(view["avatar"], avatar)
                self.assertIn(text.lower(), view["detail"].lower())
        job = dict(action="ingest", state="complete", result=dict(total_records=19, accepted=19),
                   resource_release={"verified": True})
        self.assertEqual(presentation(job)["tone"], "success")
        job["result"].update(accepted=17, manual_review=2)
        view = presentation(job)
        self.assertEqual(view["tone"], "success")
        self.assertIn("2 require manual review", view["detail"])
        self.assertIn("Resources released", view["detail"])
        job["resource_release"]["verified"] = False
        self.assertNotIn("Resources released", presentation(job)["detail"])

    def test_atomic_snapshot_survives_new_store(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "status.json"
            store = VaultStatusStore(path)
            store.write(dict(job_id="old", state="complete"))
            store.write(dict(job_id="new", state="starting"))
            self.assertEqual(VaultStatusStore(path).read()["job_id"], "new")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_worker_complete_waits_for_release(self):
        with tempfile.TemporaryDirectory() as directory:
            status = Path(directory) / "status.json"
            status.write_text(json.dumps(dict(state="complete", stage="embeddings")), encoding="utf-8")
            job = dict(action="ingest", state="running", control_status_path=status)
            with patch.dict(server.JOBS, {"sim": job}, clear=True):
                self.assertEqual(server.job_payload("sim")["state"], "releasing")
                job["state"] = "releasing"
                self.assertEqual(server.job_payload("sim")["presentation"]["avatar"], "working")

    def test_superseded_monitor_cannot_publish(self):
        with tempfile.TemporaryDirectory() as directory:
            store = VaultStatusStore(Path(directory) / "status.json")
            store.write(dict(job_id="new", state="starting"))
            with patch.object(server, "VAULT_STATUS_STORE", store), patch.object(server, "emit_host_state") as emit:
                server._monitor_vault_operation("old")
                emit.assert_not_called()
                self.assertEqual(store.read()["job_id"], "new")

    def test_simulated_monitor_publishes_only_changes_and_saves_final_result(self):
        with tempfile.TemporaryDirectory() as directory:
            store = VaultStatusStore(Path(directory) / "status.json")
            store.write(dict(job_id="sim", state="starting"))
            events = []
            for state, stage in [("running", ""), ("running", "integration"), ("running", "embeddings"),
                                 ("verifying", ""), ("releasing", ""), ("complete", "")]:
                job = dict(job_id="sim", action="ingest", state=state, stage=stage)
                if state == "complete":
                    job.update(result=dict(total_records=19, accepted=17, manual_review=2),
                               resource_release=dict(verified=True))
                job["presentation"] = presentation(job)
                events.append(job)
            with patch.object(server, "VAULT_STATUS_STORE", store), patch.dict(server.JOBS, {"sim": {}}), \
                 patch.object(server, "job_payload", side_effect=events), patch.object(server.time, "sleep"), \
                 patch.object(server, "emit_host_state") as state, patch.object(server, "emit") as terminal:
                server._monitor_vault_operation("sim")
            self.assertEqual(state.call_count, 5)
            terminal.assert_called_once_with("vault_terminal", state="success",
                                             status="Finished! Review the outstanding records in the Vault Review Queue.")
            self.assertEqual(store.read()["state"], "complete")
            self.assertTrue(store.read()["resource_release"]["verified"])

    def test_pause_resume_stop_and_checkpoint_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control = root / "control.json"
            process = Mock()
            process.poll.return_value = None
            job = dict(session_id="owner", action="ingest", state="running",
                       process=process, control_path=control)
            with patch.dict(server.JOBS, {"job": job}, clear=True), patch.object(server, "VAULT_ROOT", root):
                for command, expected in [("pause", "pause"), ("resume", "run"), ("stop", "stop")]:
                    response = server.control_vault_action("owner", "job", command)
                    self.assertEqual(response["job_id"], "job")
                    self.assertEqual(json.loads(control.read_text(encoding="utf-8"))["command"], expected)
                run = root / "00_System/Data/vault-v2/daily/run"
                run.mkdir(parents=True)
                (run / "state.json").write_text("{}", encoding="utf-8")
                (run / "source-manifest.json").write_text("{}", encoding="utf-8")
                job.update(state="stopped", run_dir=str(run), saved_checkpoint=True)
                process.poll.return_value = 0
                with patch.object(server, "start_vault_action", return_value="new") as start:
                    self.assertEqual(server.control_vault_action("owner", "job", "resume")["job_id"], "new")
                    start.assert_called_once_with("owner", "ingest", resume_run=run)


if __name__ == "__main__":
    unittest.main()
