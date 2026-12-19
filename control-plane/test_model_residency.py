import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402


class ModelResidencyTests(unittest.TestCase):
    def tearDown(self):
        with server.MODEL_ACTIVITY_LOCK:
            server.MODEL_IN_FLIGHT.clear()
            server.MODEL_LAST_USED.clear()

    def test_host_admission_performs_preload_without_python_ollama_load(self):
        with patch.object(server, "inference_lease", return_value=nullcontext({"detail": "host loaded", "residency": {}})) as lease, \
             patch.object(server, "post_json", return_value={"details": {}}) as post:
            result = server.preload_ollama_model("test-model")
        self.assertTrue(result["ok"])
        lease.assert_called_once_with(
            "test-model", server.OLLAMA_URL,
            context_length=server.HOME_CONTEXT_TOKENS,
            allow_calibration=False,
        )
        self.assertEqual(
            [call.args[0] for call in post.call_args_list],
            [f"{server.OLLAMA_URL}/api/show"],
            "metadata lookup is allowed; Python must not issue a model load/generate request",
        )

    def test_inflight_model_is_not_evicted(self):
        original_sessions = dict(server.SESSIONS)
        with server.SESSION_LOCK:
            server.SESSIONS["test-home"] = {"surface": "home", "last_seen": time.monotonic()}
        try:
            with server.MODEL_ACTIVITY_LOCK:
                server.MODEL_IN_FLIGHT["active-model"] = 1
                server.MODEL_LAST_USED["active-model"] = time.monotonic() - 3_600
            catalog = {"available": True, "loaded_details": [{"name": "active-model", "size_vram": 1_000}]}
            with patch.object(server, "ollama_catalog", return_value=catalog), \
                 patch.object(server, "unload_ollama_model") as unload:
                result = server.monitor_ollama_models()
            unload.assert_not_called()
            self.assertEqual(result["unloaded"], [])
        finally:
            with server.SESSION_LOCK:
                server.SESSIONS.clear()
                server.SESSIONS.update(original_sessions)

    def test_idle_model_is_evicted_without_deleting_catalogue(self):
        with patch.object(server, "ollama_update_in_progress", return_value=False), \
             patch.object(server, "observe_ollama_runtime_identity", return_value=(False, {})), \
             patch.object(server, "ollama_status", return_value={"available": True}), \
             patch.object(server, "release_idle_ollama_models", return_value={"unloaded": ["idle-model"]}) as release:
            result = server.monitor_ollama_models()
        release.assert_called_once_with()
        self.assertEqual(result["unloaded"], ["idle-model"])

    def test_idle_release_delegates_selection_and_unload_to_rust_host(self):
        with patch.object(server, "host_release_idle_models", return_value={"models": ["idle-model"], "detail": "released"}) as release:
            result = server.release_idle_ollama_models(force=True)
        release.assert_called_once_with(endpoint=server.OLLAMA_URL, force=True)
        self.assertEqual(result["unloaded"], ["idle-model"])

    def test_recovery_does_not_preload_even_with_home_session(self):
        with patch.object(server, "ollama_update_in_progress", return_value=False), \
             patch.object(server, "observe_ollama_runtime_identity", return_value=(False, {})), \
             patch.object(server, "ollama_status", return_value={"available": True}), \
             patch.object(server, "release_idle_ollama_models", return_value={"unloaded": []}), \
             patch.dict(server.SESSIONS, {"home": {"surface": "home"}}), \
             patch.object(server, "preload_ollama_model") as preload:
            self.assertEqual(server.monitor_ollama_models()["state"], "nominal")
        preload.assert_not_called()

    def test_missing_home_model_stays_unloaded_without_active_home_session(self):
        with patch.object(server, "ollama_update_in_progress", return_value=False), \
             patch.object(server, "observe_ollama_runtime_identity", return_value=(False, {})), \
             patch.object(server, "ollama_status", return_value={"available": True}), \
             patch.object(server, "release_idle_ollama_models", return_value={"unloaded": []}) as release, \
             patch.object(server, "preload_ollama_model") as preload:
            self.assertEqual(server.monitor_ollama_models()["state"], "nominal")
        release.assert_called_once_with()
        preload.assert_not_called()

    def test_home_model_eviction_policy_is_owned_by_rust_host(self):
        with patch.object(server, "ollama_update_in_progress", return_value=False), \
             patch.object(server, "observe_ollama_runtime_identity", return_value=(False, {})), \
             patch.object(server, "ollama_status", return_value={"available": True}), \
             patch.object(server, "release_idle_ollama_models", return_value={"unloaded": []}) as release:
            server.monitor_ollama_models()
        release.assert_called_once_with()

    def test_idle_session_cleanup_preserves_home_model(self):
        original_done = server.IDLE_SHUTDOWN_DONE
        with server.SESSION_LOCK:
            original_sessions = dict(server.SESSIONS)
            server.SESSIONS.clear()
        server.IDLE_SHUTDOWN_DONE = False
        try:
            with patch.object(server, "release_idle_ollama_models") as release, \
                 patch.object(server, "release_workloads"):
                server.shutdown_idle_workloads()
            release.assert_called_once_with(force=True)
        finally:
            server.IDLE_SHUTDOWN_DONE = original_done
            with server.SESSION_LOCK:
                server.SESSIONS.clear()
                server.SESSIONS.update(original_sessions)

    def test_explicit_unload_path_still_releases_home_model(self):
        with patch.object(server, "release_idle_ollama_models") as release:
            server._unload_ollama_models()
        release.assert_called_once_with(force=True)

    def test_gpu_status_uses_rust_host_snapshot(self):
        snapshot = {
            "adapters": ["Radeon RX 7800 XT"],
            "total_bytes": 16 * 1024**3,
            "used_bytes": 5 * 1024**3,
            "free_bytes": 11 * 1024**3,
            "process_allocations": [{"pid": 123, "bytes": 5 * 1024**3}],
        }
        with patch.object(server, "host_gpu_snapshot", return_value=snapshot) as read:
            result = server.gpu_status()
        read.assert_called_once_with(server.OLLAMA_URL)
        self.assertEqual(result["used_bytes"], snapshot["used_bytes"])
        self.assertEqual(result["free_bytes"], snapshot["free_bytes"])
        self.assertEqual(result["process_allocations"], snapshot["process_allocations"])

    def test_unload_delegates_ownership_and_verification_to_rust_host(self):
        with patch.object(server, "host_unload_model", return_value={"ok": True, "state": "unloaded"}) as unload, \
             patch.object(server, "record_model_residency_event"):
            self.assertTrue(server.unload_ollama_model("reloadable-model"))
        unload.assert_called_once_with("reloadable-model", server.OLLAMA_URL)

    def test_ai_admission_uses_rust_host_workload_lease(self):
        original = (server.GPU_OWNER, server.GPU_AI_ADMISSIONS)
        try:
            server.GPU_OWNER = "NONE"
            server.GPU_AI_ADMISSIONS = 0
            with patch.object(server, "host_gpu_lease", return_value=nullcontext("lease")) as lease:
                with server.ai_gpu_admission():
                    self.assertEqual(server.GPU_AI_ADMISSIONS, 1)
            lease.assert_called_once_with("ai", server.OLLAMA_URL)
            self.assertEqual(server.GPU_AI_ADMISSIONS, 0)
        finally:
            server.GPU_OWNER, server.GPU_AI_ADMISSIONS = original

    def test_rust_host_denial_stops_ai_work_before_the_body_runs(self):
        entered = False
        with patch.object(server, "host_gpu_lease", side_effect=RuntimeError("renderer lease is active")):
            with self.assertRaisesRegex(RuntimeError, "renderer lease is active"):
                with server.ai_gpu_admission():
                    entered = True
        self.assertFalse(entered)


if __name__ == "__main__":
    unittest.main()
