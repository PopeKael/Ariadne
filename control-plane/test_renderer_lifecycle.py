import unittest
from pathlib import Path
from unittest.mock import patch

import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402


@patch.object(server, "NATIVE_VIDEO_ENABLED", False)
class RendererLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.host_acquire_patch = patch.object(server, "host_acquire_gpu_lease", return_value="renderer-test-lease")
        self.host_acquire_patch.start()
        self.host_release_patch = patch.object(server, "host_release_gpu_lease")
        self.host_release_patch.start()
        self.host_verify_patch = patch.object(server, "host_verify_gpu_lease_capacity", return_value={"ok": True})
        self.host_verify_patch.start()
        self.original = {
            "owner": server.GPU_OWNER,
            "transition": server.GPU_TRANSITION_STATE,
            "detail": server.GPU_TRANSITION_DETAIL,
            "operation": server.GPU_TRANSITION_OPERATION,
            "started": server.GPU_TRANSITION_STARTED_AT,
            "lifecycle": server.RENDERER_LIFECYCLE_STATE,
            "error": server.RENDERER_LIFECYCLE_ERROR,
            "stop_requested": server.RENDERER_STOP_REQUESTED,
            "deadline": server.RENDERER_START_DEADLINE_SECONDS,
            "poll": server.RENDERER_POLL_INTERVAL_SECONDS,
        }
        server.GPU_OWNER = "TRANSITION"
        server.GPU_TRANSITION_STATE = "AI_DRAINING"
        server.GPU_TRANSITION_DETAIL = "transition"
        server.GPU_TRANSITION_OPERATION = "test-operation"
        server.GPU_TRANSITION_STARTED_AT = 1.0
        server.RENDERER_LIFECYCLE_STATE = "STARTING_WSL"
        server.RENDERER_LIFECYCLE_ERROR = None
        server.RENDERER_STOP_REQUESTED = False

    def tearDown(self):
        self.host_acquire_patch.stop()
        self.host_release_patch.stop()
        self.host_verify_patch.stop()
        server.GPU_OWNER = self.original["owner"]
        server.GPU_TRANSITION_STATE = self.original["transition"]
        server.GPU_TRANSITION_DETAIL = self.original["detail"]
        server.GPU_TRANSITION_OPERATION = self.original["operation"]
        server.GPU_TRANSITION_STARTED_AT = self.original["started"]
        server.RENDERER_LIFECYCLE_STATE = self.original["lifecycle"]
        server.RENDERER_LIFECYCLE_ERROR = self.original["error"]
        server.RENDERER_STOP_REQUESTED = self.original["stop_requested"]
        server.RENDERER_START_DEADLINE_SECONDS = self.original["deadline"]
        server.RENDERER_POLL_INTERVAL_SECONDS = self.original["poll"]

    def test_slow_backend_eventually_becomes_ready(self):
        responses = iter([
            {"state": "starting", "lifecycle_state": "WAITING_FOR_HEALTH", "detail": "warming"},
            {"state": "starting", "lifecycle_state": "WAITING_FOR_HEALTH", "detail": "warming"},
            {"state": "online", "lifecycle_state": "READY", "detail": "ready"},
        ])
        with patch.object(server, "_start_wan2gp_backend", return_value={"ok": True}), \
             patch.object(server, "wan2gp_status", side_effect=lambda **_: next(responses)), \
             patch.object(server, "log_renderer_lifecycle"):
            server._renderer_start_worker("test-operation")
        self.assertEqual(server.GPU_OWNER, "RENDERER")
        self.assertEqual(server.RENDERER_LIFECYCLE_STATE, "READY")
        server.host_acquire_gpu_lease.assert_called_once_with(
            "renderer", server.OLLAMA_URL,
            min_free_bytes=int(server.RENDERER_MIN_FREE_VRAM_GB * 1024**3),
        )

    def test_backend_reserve_is_verified_after_it_becomes_ready(self):
        with patch.object(server, "_start_wan2gp_backend", return_value={"ok": True}), \
             patch.object(server, "wan2gp_status", return_value={"state": "online", "lifecycle_state": "READY", "detail": "ready"}), \
             patch.object(server, "host_verify_gpu_lease_capacity") as verify, \
             patch.object(server, "log_renderer_lifecycle"):
            server._renderer_start_worker("test-operation")
        verify.assert_called_once_with(
            "renderer-test-lease",
            int(server.RENDERER_MIN_FREE_VRAM_GB * 1024**3),
            server.OLLAMA_URL,
        )
        self.assertEqual(server.GPU_OWNER, "RENDERER")

    def test_reserve_failure_stops_backend_and_releases_lease(self):
        with patch.object(server, "_start_wan2gp_backend", return_value={"ok": True}), \
             patch.object(server, "wan2gp_status", return_value={"state": "online", "lifecycle_state": "READY", "detail": "ready"}), \
             patch.object(server, "host_verify_gpu_lease_capacity", side_effect=RuntimeError("1 GiB reserve is not available")), \
             patch.object(server, "_stop_wan2gp_backend") as stop_backend, \
             patch.object(server, "log_renderer_lifecycle"):
            server._renderer_start_worker("test-operation")
        stop_backend.assert_called_once()
        server.host_release_gpu_lease.assert_called_once_with("renderer-test-lease", server.OLLAMA_URL)
        self.assertEqual(server.RENDERER_LIFECYCLE_STATE, "ERROR")
        self.assertIn("1 GiB reserve", server.RENDERER_LIFECYCLE_ERROR)

    def test_genuine_start_deadline_becomes_error(self):
        server.RENDERER_START_DEADLINE_SECONDS = 0.02
        server.RENDERER_POLL_INTERVAL_SECONDS = 0.01
        with patch.object(server, "_start_wan2gp_backend", return_value={"ok": True}), \
             patch.object(server, "wan2gp_status", return_value={"state": "starting", "lifecycle_state": "WAITING_FOR_HEALTH", "detail": "warming"}), \
             patch.object(server, "log_renderer_lifecycle"):
            server._renderer_start_worker("test-operation")
        self.assertEqual(server.GPU_OWNER, "NONE")
        self.assertEqual(server.RENDERER_LIFECYCLE_STATE, "ERROR")
        self.assertIn("did not become ready", server.RENDERER_LIFECYCLE_ERROR)

    def test_stop_worker_returns_gpu_to_none(self):
        with patch.object(server, "gpu_status", return_value={"available": True, "free_gb": 12}), \
             patch.object(server, "_stop_wan2gp_backend", return_value={"ok": True}), \
             patch.object(server, "wan2gp_status", return_value={"state": "offline", "lifecycle_state": "STOPPED"}), \
             patch.object(server, "log_renderer_lifecycle"):
            server._renderer_stop_worker("test-operation")
        self.assertEqual(server.GPU_OWNER, "NONE")
        self.assertEqual(server.RENDERER_LIFECYCLE_STATE, "STOPPED")

    def test_stop_worker_releases_gpu_when_renderer_port_is_unmanaged(self):
        with patch.object(server, "gpu_status", return_value={"available": True, "free_gb": 12}), \
             patch.object(server, "_stop_wan2gp_backend", return_value={"ok": True}), \
             patch.object(server, "wan2gp_status", return_value={
                 "state": "error",
                 "detail": "Port 8766 is occupied but is not the Ariadne renderer service.",
             }), \
             patch.object(server, "log_renderer_lifecycle"), \
             patch.object(server, "announce_media_lifecycle"):
            server._renderer_stop_worker("test-operation")
        self.assertEqual(server.GPU_OWNER, "NONE")
        self.assertEqual(server.GPU_TRANSITION_STATE, "IDLE")
        self.assertEqual(server.RENDERER_LIFECYCLE_STATE, "ERROR")
        self.assertIn("occupied by another service", server.RENDERER_LIFECYCLE_ERROR)

    def test_stopping_idle_renderer_is_silent(self):
        server.GPU_OWNER = "AI"
        server.GPU_TRANSITION_STATE = "IDLE"
        with patch.object(server, "wan2gp_status", return_value={
            "state": "offline",
            "lifecycle_state": "STOPPED",
            "detail": "Linux video renderer is stopped - port 8766 is not listening",
        }), patch.object(server, "announce_media_lifecycle") as announce:
            result = server.stop_wan2gp()
        self.assertTrue(result["ok"])
        announce.assert_not_called()

    def test_running_renderer_is_adopted_without_duplicate_process(self):
        server.GPU_OWNER = "NONE"
        server.GPU_TRANSITION_STATE = "IDLE"
        server.GPU_TRANSITION_DETAIL = "GPU is available to the next approved workload."
        payload = {"online": True, "device": "ROCm0 AMD Radeon RX 7800 XT", "vram_total": 16 * 1024**3, "vram_free": 12 * 1024**3, "clip": {"state": "idle"}}
        with patch.object(server, "json_http", return_value=payload):
            result = server.wan2gp_status()
        self.assertEqual(result["lifecycle_state"], "READY")
        self.assertEqual(server.GPU_OWNER, "RENDERER")

    def test_occupied_port_is_not_given_a_second_renderer_process(self):
        with patch.object(server, "json_http", return_value={"service": "other"}), \
             patch.object(server.subprocess, "Popen") as popen:
            result = server._start_wan2gp_backend()
        self.assertFalse(result["ok"])
        self.assertIn("occupied", result["message"])
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
