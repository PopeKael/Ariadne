import unittest
from unittest.mock import Mock, patch

import server


class MediaWorkspaceLifecycleTests(unittest.TestCase):
    def test_expired_timer_cannot_stop_a_new_session(self):
        timers = []
        def make_timer(delay, callback):
            timer = Mock()
            timer.callback = callback
            timers.append(timer)
            return timer
        with patch.object(server.threading, "Timer", side_effect=make_timer), \
             patch.dict(server.MEDIA_WORKSPACE_TIMERS, {}, clear=True), \
             patch.dict(server.MEDIA_WORKSPACE_SESSIONS, {"image": {}}, clear=True), \
             patch.object(server, "stop_image_engine") as stop, \
             patch.object(server, "IMAGE_GPU_LEASE_ID", "owned"):
            server._schedule_media_workspace_reconcile("image", 3)
            server.update_media_workspace_session({"workload": "image", "action": "open", "session_id": "a" * 32})
            timers[0].callback()
            stop.assert_not_called()
            timers[1].callback()
            stop.assert_not_called()

    def test_last_closed_session_releases_its_workload(self):
        with patch.dict(server.MEDIA_WORKSPACE_TIMERS, {}, clear=True), \
             patch.dict(server.MEDIA_WORKSPACE_SESSIONS, {"image": {}}, clear=True), \
             patch.object(server, "_schedule_media_workspace_reconcile"), \
             patch.object(server, "stop_image_engine") as stop, \
             patch.object(server, "IMAGE_GPU_LEASE_ID", "owned"):
            server.update_media_workspace_session({"workload": "image", "action": "open", "session_id": "a" * 32})
            server.update_media_workspace_session({"workload": "image", "action": "close", "session_id": "a" * 32})
            server._reconcile_media_workspace("image")
            stop.assert_not_called()
            server.MEDIA_WORKSPACE_SESSIONS["image"]["a" * 32]["closed_at"] -= server.MEDIA_WORKSPACE_CLOSE_GRACE_SECONDS + 1
            server._reconcile_media_workspace("image")
            stop.assert_called_once()

    def test_late_heartbeat_does_not_reopen_closed_session(self):
        with patch.dict(server.MEDIA_WORKSPACE_SESSIONS, {"image": {}}, clear=True), \
             patch.object(server, "_schedule_media_workspace_reconcile"):
            body = {"workload": "image", "session_id": "a" * 32}
            for action in ("open", "close", "heartbeat"):
                server.update_media_workspace_session({**body, "action": action})
            self.assertIsNotNone(server.MEDIA_WORKSPACE_SESSIONS["image"]["a" * 32]["closed_at"])

    def test_expired_heartbeat_requests_reregistration(self):
        with patch.dict(server.MEDIA_WORKSPACE_SESSIONS, {"image": {}}, clear=True), \
             patch.object(server, "_schedule_media_workspace_reconcile"):
            body = {"workload": "image", "session_id": "a" * 32}
            result, status = server.update_media_workspace_session({**body, "action": "heartbeat"})
            self.assertEqual(status, 409)
            self.assertFalse(result["ok"])
            server.update_media_workspace_session({**body, "action": "open"})
            self.assertEqual(server.update_media_workspace_session({**body, "action": "heartbeat"})[1], 200)

    def test_stop_during_video_start_leaves_cleanup_to_start_worker(self):
        with patch.object(server, "NATIVE_VIDEO_ENABLED", True), \
             patch.object(server, "RENDERER_START_THREAD", Mock(is_alive=Mock(return_value=True))), \
             patch.object(server, "RENDERER_STOP_THREAD", None), \
             patch.object(server, "GPU_TRANSITION_STATE", "WAITING_FOR_HEALTH"), \
             patch.object(server, "RENDERER_STOP_REQUESTED", False), \
             patch.object(server, "wan2gp_status", return_value={"state": "starting"}), \
             patch.object(server, "renderer_is_busy", return_value=False), \
             patch.object(server.threading, "Thread") as thread:
            result = server.stop_wan2gp()
            self.assertTrue(result["ok"])
            self.assertTrue(server.RENDERER_STOP_REQUESTED)
            thread.assert_not_called()


if __name__ == "__main__":
    unittest.main()
