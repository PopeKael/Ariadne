from __future__ import annotations

import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, call, patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402


class VaultGpuWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.original = {
            "owner": server.GPU_OWNER,
            "admissions": server.GPU_AI_ADMISSIONS,
            "reservation": server.GPU_VAULT_RESERVATION,
            "transition": server.GPU_TRANSITION_STATE,
            "transition_detail": server.GPU_TRANSITION_DETAIL,
            "home_model": server.HOME_CHAT_MODEL,
            "ingest_model": server.OLLAMA_CHAT_MODEL,
            "vault_ingest_model": server.VAULT_INGESTION_MODEL,
            "home_preload_thread": server.HOME_MODEL_PRELOAD_THREAD,
            "jobs": server.JOBS,
            "sessions": server.SESSIONS,
        }
        server.GPU_OWNER = "NONE"
        server.GPU_AI_ADMISSIONS = 0
        server.GPU_VAULT_RESERVATION = None
        server.GPU_TRANSITION_STATE = "IDLE"
        server.GPU_TRANSITION_DETAIL = "GPU is available."
        server.HOME_CHAT_MODEL = "home-model"
        server.OLLAMA_CHAT_MODEL = "ingestion-model"
        server.VAULT_INGESTION_MODEL = "ingestion-model"
        server.JOBS = {}
        server.SESSIONS = {}
        self.inference_lease_patch = patch.object(
            server, "inference_lease", side_effect=lambda *args, **kwargs: nullcontext()
        )
        self.inference_lease_mock = self.inference_lease_patch.start()
        self.gpu_lease_patch = patch.object(
            server, "host_gpu_lease", return_value=nullcontext("test-gpu-lease")
        )
        self.gpu_lease_patch.start()
        self.host_gpu_acquire_patch = patch.object(server, "host_acquire_gpu_lease", return_value="vault-gpu-lease")
        self.host_gpu_acquire_patch.start()
        self.host_gpu_release_patch = patch.object(server, "host_release_gpu_lease")
        self.host_gpu_release_patch.start()
        with server.MODEL_ACTIVITY_LOCK:
            server.MODEL_IN_FLIGHT.clear()
            server.MODEL_LAST_USED.clear()

    def test_session_ttl_does_not_expire_active_vault_job(self):
        server.SESSIONS = {"session": {"last_seen": 1.0, "surface": "knowledge-vault"}}
        server.JOBS = {"job": {"session_id": "session", "state": "running"}}
        with patch.object(server.time, "monotonic", return_value=1000.0), \
             patch.object(server, "_close_session") as close_session:
            server._expire_sessions()
        close_session.assert_not_called()

    def test_session_ttl_still_expires_idle_session(self):
        server.SESSIONS = {"session": {"last_seen": 1.0, "surface": "knowledge-vault"}}
        server.JOBS = {}
        with patch.object(server.time, "monotonic", return_value=1000.0), \
             patch.object(server, "_close_session") as close_session:
            server._expire_sessions()
        close_session.assert_called_once_with("session")

    def tearDown(self):
        self.inference_lease_patch.stop()
        self.gpu_lease_patch.stop()
        self.host_gpu_acquire_patch.stop()
        self.host_gpu_release_patch.stop()
        with server.GPU_ARBITRATION_LOCK:
            server.GPU_OWNER = self.original["owner"]
            server.GPU_AI_ADMISSIONS = self.original["admissions"]
            server.GPU_VAULT_RESERVATION = self.original["reservation"]
            server.GPU_TRANSITION_STATE = self.original["transition"]
            server.GPU_TRANSITION_DETAIL = self.original["transition_detail"]
        server.HOME_CHAT_MODEL = self.original["home_model"]
        server.OLLAMA_CHAT_MODEL = self.original["ingest_model"]
        server.VAULT_INGESTION_MODEL = self.original["vault_ingest_model"]
        server.HOME_MODEL_PRELOAD_THREAD = self.original["home_preload_thread"]
        server.JOBS = self.original["jobs"]
        server.SESSIONS = self.original["sessions"]
        with server.MODEL_ACTIVITY_LOCK:
            server.MODEL_IN_FLIGHT.clear()
            server.MODEL_LAST_USED.clear()

    def test_page_entry_checks_idle_gpu_and_loads_protected_ingestion_model(self):
        server.GPU_OWNER = "AI"
        catalog = {"available": True, "loaded": [], "loaded_details": []}
        with patch.object(server, "ollama_catalog", side_effect=[catalog, {"available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model", "context_length": 16_384}]}]), \
             patch.object(server, "release_idle_ollama_models", return_value={"available": True, "unloaded": ["old-model"], "protected": []}), \
             patch.object(server, "host_acquire_model_lease", return_value="host-lease") as acquire, \
             patch.object(server, "host_release_model_lease") as release, \
             patch.object(server, "preload_ollama_model", return_value={"ok": True, "model": "ingestion-model"}) as preload:
            result = server.vault_gpu_entry_preflight("session-1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["models_released"], [])
        acquire.assert_called_once_with("ingestion-model", server.OLLAMA_URL,
                                        context_length=16_384, allow_calibration=True,
                                        restore_previous_models_on_failure=False)
        preload.assert_not_called()
        self.assertIn("resident", result["detail"])
        self.assertEqual(server.MODEL_IN_FLIGHT.get("ingestion-model"), 1)
        self.assertEqual(server.GPU_OWNER, "VAULT")
        self.assertEqual(server.GPU_VAULT_RESERVATION, result["_gpu_reservation_id"])

    def test_active_ingest_keeps_gpu_lease_during_cpu_only_nomic_embedding(self):
        process = MagicMock(spec=server.subprocess.Popen)
        process.poll.return_value = None

        session = {"surface": "knowledge-vault", "jobs": {"job"},
                   "ingestion_model": "gpt-oss:20b", "ingestion_context_tokens": 8192,
                   "gpu_active_model": "gpt-oss:20b", "gpu_active_context_tokens": 8192,
                   "gpu_model_stage": "ingestion", "host_model_lease_id": "gpt-lease",
                   "host_gpu_lease_id": "vault-gpu", "ingestion_model_protected": True}
        job = {"session_id": "session", "action": "ingest", "state": "running",
               "process": process, "gpu_activity": nullcontext(), "gpu_model": "gpt-oss:20b"}
        server.SESSIONS = {"session": session}
        server.JOBS = {"job": job}
        runtime = {**server.VAULT_RUNTIME, "embedding_model": "nomic-embed-text:latest",
                   "embedding_context_tokens": 2048}
        with patch.object(server, "VAULT_RUNTIME", runtime), \
             patch.object(server, "host_release_model_lease") as release_model, \
             patch.object(server, "host_update_vault_gpu_lease_model") as update_gpu, \
             patch.object(server, "host_acquire_model_lease") as acquire:
            embedding = server._change_vault_model_stage("session", "job", "embedding")
            self.assertTrue(embedding["cpu_only"])
            self.assertEqual(embedding["model"], "nomic-embed-text:latest")
            self.assertEqual(session["gpu_model_stage"], "embedding")
            self.assertEqual(session["gpu_active_model"], "gpt-oss:20b")
            ingestion = server._change_vault_model_stage("session", "job", "ingestion")
        self.assertEqual(ingestion["model"], "gpt-oss:20b")
        self.assertEqual(session["gpu_model_stage"], "ingestion")
        self.assertEqual(session["host_model_lease_id"], "gpt-lease")
        update_gpu.assert_not_called()
        release_model.assert_not_called()
        acquire.assert_not_called()

    def test_active_ingest_transfers_and_restores_lease_for_gpu_embedding_model(self):
        process = MagicMock(spec=server.subprocess.Popen)
        process.poll.return_value = None

        session = {"surface": "knowledge-vault", "jobs": {"job"},
                   "ingestion_model": "gpt-oss:20b", "ingestion_context_tokens": 16384,
                   "gpu_active_model": "gpt-oss:20b", "gpu_active_context_tokens": 16384,
                   "gpu_model_stage": "ingestion", "host_model_lease_id": "gpt-lease",
                   "host_gpu_lease_id": "vault-gpu", "ingestion_model_protected": True}
        job = {"session_id": "session", "action": "ingest", "state": "running",
               "process": process, "gpu_activity": nullcontext(), "gpu_model": "gpt-oss:20b"}
        server.SESSIONS = {"session": session}
        server.JOBS = {"job": job}
        runtime = {**server.VAULT_RUNTIME, "embedding_model": "custom-gpu-embed:latest",
                   "embedding_context_tokens": 2048}
        with patch.object(server, "VAULT_RUNTIME", runtime), \
             patch.object(server, "host_release_model_lease") as release_model, \
             patch.object(server, "host_update_vault_gpu_lease_model") as update_gpu, \
             patch.object(server, "release_idle_ollama_models", return_value={"available": True}), \
             patch.object(server, "host_acquire_model_lease", side_effect=["embed-lease", "gpt-lease-2"]) as acquire, \
             patch.object(server, "model_activity", side_effect=lambda *args, **kwargs: nullcontext()), \
             patch.dict(server.MODEL_IN_FLIGHT, {"gpt-oss:20b": 1}, clear=True):
            embedding = server._change_vault_model_stage("session", "job", "embedding")
            self.assertEqual(embedding["model"], "custom-gpu-embed:latest")
            self.assertEqual(session["gpu_model_stage"], "embedding")
            self.assertEqual(job["gpu_model"], "custom-gpu-embed:latest")
            ingestion = server._change_vault_model_stage("session", "job", "ingestion")
        self.assertEqual(ingestion["model"], "gpt-oss:20b")
        self.assertEqual(session["gpu_model_stage"], "ingestion")
        self.assertEqual(session["host_model_lease_id"], "gpt-lease-2")
        self.assertEqual(update_gpu.call_count, 2)
        self.assertEqual(release_model.call_count, 2)
        self.assertEqual(acquire.call_args_list[0].kwargs["inference_kind"], "embed")
        self.assertEqual(acquire.call_args_list[1].kwargs["inference_kind"], "generate")

    def test_page_entry_refusal_comes_from_rust_host_lease(self):
        server.GPU_AI_ADMISSIONS = 1
        with patch.object(server, "ollama_catalog", return_value={"available": True, "loaded": [], "loaded_details": []}), \
             patch.object(server, "host_acquire_gpu_lease", side_effect=RuntimeError("Rust host has active GPU leases; exclusive workload admission was denied.")):
            result = server.vault_gpu_entry_preflight()
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "busy")
        self.assertIn("Rust host", result["detail"])

    def test_completed_run_with_retryable_failure_remains_recoverable(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / "00_System/Data/vault-v2/daily/20261022T133011Z"
            run.mkdir(parents=True)
            stable_id = "sha256:retryable"
            relative = "Failed/retryable.md"
            (root / relative).parent.mkdir(parents=True)
            (root / relative).write_text("retry me", encoding="utf-8")
            record = {"stable_source_id": stable_id, "relative_path": "Inbox/retryable.md"}
            state = {"integrated_paths": {stable_id: relative}, "completed": {
                stable_id: {"outcome": {"status": "retryable_processing_failure"}}
            }}
            (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
            (run / "source-manifest.json").write_text(json.dumps({"records": [record]}), encoding="utf-8")
            (run / "completion-report.json").write_text(json.dumps({"unresolved_count": 1}), encoding="utf-8")
            plan = {"mode": "read_only_v2_inbox_plan", "manifest_sha256": "matching",
                    "selected_count": 0, "sources": []}
            with patch.object(server, "VAULT_ROOT", root), \
                 patch.object(server, "_vault_current_ingest_plan", return_value=plan):
                self.assertEqual(server._vault_ingest_recovery(), run)

    def test_new_inbox_plan_does_not_resume_unrelated_historical_run(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / "00_System/Data/vault-v2/daily/20261012T023448Z"
            run.mkdir(parents=True)
            stable_id = "sha256:old-source"
            relative = "Processed/old-source.md"
            (root / relative).parent.mkdir(parents=True)
            source = root / relative
            source.write_text("old accepted content", encoding="utf-8")
            import hashlib
            canonical_hash = hashlib.sha256(b"old accepted content").hexdigest()
            record = {"stable_source_id": stable_id, "relative_path": "Inbox/old-source.md",
                      "canonical_content_sha256": canonical_hash}
            state = {"integrated_paths": {stable_id: relative}, "completed": {
                stable_id: {"outcome": {"status": "retryable_processing_failure"}}
            }}
            (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
            (run / "source-manifest.json").write_text(json.dumps({"records": [record]}), encoding="utf-8")
            (run / "completion-report.json").write_text(json.dumps({"unresolved_count": 1}), encoding="utf-8")
            current = {"mode": "read_only_v2_inbox_plan", "manifest_sha256": "new-batch",
                       "selected_count": 1,
                       "sources": [{"stable_source_id": "sha256:new-source",
                                    "canonical_content_sha256": "new-content-hash"}]}
            with patch.object(server, "VAULT_ROOT", root), \
                 patch.object(server, "_vault_current_ingest_plan", return_value=current):
                self.assertIsNone(server._vault_ingest_recovery())

    def test_model_admission_failure_releases_vault_lease_without_reloading_home_model(self):
        with patch.object(server, "_wait_for_home_model_preload", return_value={"ok": True}), \
             patch.object(server, "ollama_catalog", return_value={"available": True, "loaded": [], "loaded_details": []}), \
             patch.object(server, "host_acquire_model_lease", side_effect=RuntimeError("verified profile exceeds free VRAM")), \
             patch.object(server, "start_home_chat_model_preload") as restore:
            result = server.vault_gpu_entry_preflight("session-admission-failed")
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "model_admission_failed")
        server.host_release_gpu_lease.assert_called_once_with("vault-gpu-lease", server.OLLAMA_URL)
        restore.assert_not_called()
        self.assertIsNone(server.GPU_VAULT_RESERVATION)
        self.assertEqual(server.GPU_OWNER, "NONE")

    def test_page_entry_waits_for_in_flight_home_preload_before_gpu_handoff(self):
        class PreloadThread:
            alive = True
            joined_with = None

            def is_alive(self):
                return self.alive

            def join(self, timeout):
                self.joined_with = timeout
                self.alive = False

        thread = PreloadThread()
        server.HOME_MODEL_PRELOAD_THREAD = thread
        state = server._wait_for_home_model_preload(timeout_seconds=300)
        self.assertTrue(state["ok"])
        self.assertEqual(state["state"], "settled")
        self.assertEqual(thread.joined_with, 300)

    def test_batch_loads_once_and_governor_defers_while_reserved(self):
        catalog_before = {"available": True, "loaded": [], "loaded_details": []}
        catalog_after = {"available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model"}]}
        with patch.object(server, "preload_ollama_model") as preload:
            state = server._acquire_vault_ingestion_gpu("job-1")
        self.assertEqual(state["state"], "resident")
        preload.assert_not_called()
        self.assertEqual(server.GPU_OWNER, "VAULT")
        self.assertIsNone(server.GPU_VAULT_RESERVATION)
        self.assertEqual(server.MODEL_IN_FLIGHT.get("ingestion-model"), 1)
        with patch.object(server, "ollama_catalog") as catalog, patch.object(server, "gpu_status") as gpu:
            monitor = server.monitor_ollama_models()
        self.assertEqual(monitor["state"], "deferred")
        catalog.assert_not_called()
        gpu.assert_not_called()

    def test_batch_completion_releases_reservation_but_leaves_model_to_idle_governor(self):
        with patch.object(server, "ollama_catalog", return_value={
            "available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model"}],
        }), patch.object(server, "release_idle_ollama_models", return_value={"available": True, "unloaded": []}), \
             patch.object(server, "preload_ollama_model", return_value={"ok": True}), \
             patch.object(server, "unload_ollama_model", return_value=True) as unload:
            state = server._acquire_vault_ingestion_gpu("job-2")
            job = {"gpu_reservation_id": "job-2", "gpu_model": state["model"],
                   "gpu_activity": state["_activity"]}
            released = server._release_vault_ingestion_gpu(job)
            self.assertIsNone(server._release_vault_ingestion_gpu(job))
        unload.assert_not_called()
        self.assertEqual(released["state"], "cooldown")
        self.assertTrue(released["resident"])
        self.assertTrue(released["verified"])
        self.assertIn("Rust-host residency governor", released["detail"])
        self.assertIsNone(server.GPU_VAULT_RESERVATION)
        self.assertEqual(server.GPU_OWNER, "NONE")
        self.assertNotIn("ingestion-model", server.MODEL_IN_FLIGHT)

    def test_batch_completion_starts_page_model_idle_cooldown(self):
        session = {"ingestion_model": "ingestion-model", "ingestion_model_protected": True}
        server.SESSIONS["session-cooldown"] = session
        server.MODEL_IN_FLIGHT["ingestion-model"] = 1
        with patch.object(server.time, "monotonic", return_value=123.0):
            self.assertTrue(server._start_vault_session_model_cooldown("session-cooldown", "ingestion-model"))
        self.assertTrue(session["ingestion_model_protected"])
        self.assertTrue(session["ingestion_model_cooldown"])
        self.assertEqual(server.MODEL_IN_FLIGHT["ingestion-model"], 1)
        self.assertEqual(server.MODEL_LAST_USED["ingestion-model"], 123.0)

    def test_idle_release_is_delegated_to_rust_while_python_activity_stays_pinned(self):
        server.SESSIONS["session-cooldown"] = {
            "surface": "knowledge-vault", "ingestion_model": "ingestion-model",
            "ingestion_model_protected": True, "ingestion_model_cooldown": True,
        }
        server.MODEL_IN_FLIGHT["ingestion-model"] = 1
        server.MODEL_LAST_USED["ingestion-model"] = 0.0
        with patch.object(server, "host_release_idle_models", return_value={"models": []}) as release:
            result = server.release_idle_ollama_models()
        release.assert_called_once_with(endpoint=server.OLLAMA_URL, force=False)
        self.assertTrue(result["available"])
        self.assertEqual(result["protected"], [])
        self.assertEqual(server.MODEL_IN_FLIGHT["ingestion-model"], 1)
        self.assertTrue(server.SESSIONS["session-cooldown"]["ingestion_model_protected"])

    def test_batch_watcher_reports_cooldown_after_job_finishes(self):
        class Process:
            stdout = iter([])
            returncode = 0

            def wait(self):
                return 0

        with patch.object(server, "ollama_catalog", side_effect=[
            {"available": True, "loaded": [], "loaded_details": []},
            {"available": True, "loaded": [], "loaded_details": []},
            {"available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model"}]},
            {"available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model"}]},
        ]), patch.object(server, "release_idle_ollama_models", return_value={"available": True, "unloaded": []}), \
             patch.object(server, "preload_ollama_model", return_value={"ok": True}), \
             patch.object(server, "unload_ollama_model", return_value=True) as unload, \
             patch.object(server, "_organiser_summary", return_value={}):
            state = server._acquire_vault_ingestion_gpu("job-watch")
            process = Process()
            job = {"process": process, "state": "running", "gpu_reservation_id": "job-watch",
                   "gpu_model": state["model"], "gpu_activity": state["_activity"],
                   "gpu_state": {"state": "resident"}}
            server.JOBS["job-watch"] = job
            server._watch_action("job-watch", process)
        unload.assert_not_called()
        self.assertEqual(job["state"], "complete")
        self.assertEqual(job["gpu_state"]["state"], "cooldown")

    def test_page_exit_releases_running_batch_and_hands_off_to_home_model(self):
        with patch.object(server, "ollama_catalog", side_effect=[
            {"available": True, "loaded": [], "loaded_details": []},
            {"available": True, "loaded": [], "loaded_details": []},
            {"available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model"}]},
            {"available": True, "loaded": ["ingestion-model"], "loaded_details": [{"name": "ingestion-model"}]},
        ]), patch.object(server, "release_idle_ollama_models", return_value={"available": True, "unloaded": []}), \
             patch.object(server, "preload_ollama_model", return_value={"ok": True}), \
             patch.object(server, "unload_ollama_model", return_value=True) as unload, \
             patch.object(server, "_terminate_process"), patch.object(server, "shutdown_idle_workloads"), \
             patch.object(server, "start_home_chat_model_preload") as handoff:
            state = server._acquire_vault_ingestion_gpu("job-3")
            with server.MODEL_ACTIVITY_LOCK:
                server.MODEL_IN_FLIGHT["ingestion-model"] += 1
            server.SESSIONS["session"] = {"jobs": {"job-3"}, "surface": "knowledge-vault",
                                          "ingestion_model": "ingestion-model", "ingestion_model_protected": True}
            server.JOBS["job-3"] = {
                "session_id": "session", "state": "running", "process": None,
                "gpu_reservation_id": "job-3", "gpu_model": state["model"],
                "gpu_activity": state["_activity"],
            }
            self.assertTrue(server._close_session("session"))
        unload.assert_called_once_with("ingestion-model", reason="knowledge_vault_page_exit")
        handoff.assert_called_once_with()
        self.assertIsNone(server.GPU_VAULT_RESERVATION)

    def test_page_exit_releases_idle_ingestion_model_and_hands_off_home(self):
        with patch.object(server, "unload_ollama_model", return_value=True) as unload, \
             patch.object(server, "shutdown_idle_workloads"), \
             patch.object(server, "start_home_chat_model_preload") as handoff:
            server.MODEL_IN_FLIGHT["ingestion-model"] = 1
            server.SESSIONS["session-idle"] = {
                "jobs": set(), "surface": "knowledge-vault", "ingestion_model": "ingestion-model",
                "ingestion_model_protected": True,
            }
            self.assertTrue(server._close_session("session-idle"))
        unload.assert_called_once_with("ingestion-model", reason="knowledge_vault_page_exit")
        handoff.assert_called_once_with()
        self.assertNotIn("ingestion-model", server.MODEL_IN_FLIGHT)

    def test_preload_failure_rolls_back_gpu_reservation(self):
        with patch.object(server, "model_activity", side_effect=RuntimeError("model load failed")):
            with self.assertRaisesRegex(RuntimeError, "model load failed"):
                server._acquire_vault_ingestion_gpu("job-fail")
        self.assertIsNone(server.GPU_VAULT_RESERVATION)
        self.assertEqual(server.GPU_AI_ADMISSIONS, 0)
        self.assertEqual(server.GPU_OWNER, "NONE")
        self.assertFalse(server.MODEL_IN_FLIGHT)

    def test_ingestion_uses_local_gpu_arbitration_without_signal_service(self):
        with patch.object(server.SIGNAL_SERVICE_CLIENT, "health", side_effect=AssertionError("Knowledge Vault must not call Signal Service")), \
             patch.object(server, "model_activity", return_value=nullcontext()):
            state = server._acquire_vault_ingestion_gpu("job-independent")
        self.assertEqual(state["model"], "ingestion-model")
        server._release_vault_ingestion_gpu({"gpu_reservation_id": "job-independent", "gpu_model": state["model"],
                                             "gpu_activity": state["_activity"]})

    def test_page_entry_gpu_preflight_failure_rolls_back_reservation(self):
        catalog = {"available": False, "detail": "Ollama offline", "loaded": [], "loaded_details": []}
        with patch.object(server, "ollama_catalog", return_value=catalog):
            result = server.vault_gpu_entry_preflight("session-fail")
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "unverified")
        self.assertIsNone(server.GPU_VAULT_RESERVATION)

    def test_page_entry_model_residency_failure_unloads_partial_model(self):
        catalog = {"available": True, "loaded": [], "loaded_details": []}
        with patch.object(server, "ollama_catalog", return_value=catalog), \
             patch.object(server, "release_idle_ollama_models", return_value={"available": True, "unloaded": [], "protected": []}), \
             patch.object(server, "host_acquire_model_lease", return_value="host-lease"), \
             patch.object(server, "preload_ollama_model") as preload:
            result = server.vault_gpu_entry_preflight("session-residency-fail")
        self.assertTrue(result["ok"])
        self.assertEqual(result["_host_model_lease_id"], "host-lease")
        preload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
