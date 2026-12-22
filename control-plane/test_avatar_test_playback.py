import unittest
from unittest.mock import patch

import server


class AvatarTestPlaybackTests(unittest.TestCase):
    def test_configured_slot_is_sent_with_unique_completion_id(self):
        rows = [{"key": "idle", "animation_slots": [
            {"status": "available"}, {"status": "available"}, {"status": "none"},
        ]}]
        with patch.object(server, "effective_avatar", return_value=({"enabled": True, "asset_directory": "pack"}, None)), \
             patch.object(server, "avatar_pack_status", return_value={"states": rows}), \
             patch.object(server, "animation_rows"), patch.object(server, "emit", return_value=True) as emit:
            result = server.avatar_test_play("idle", 1)
            self.assertTrue(result["ok"])
            self.assertEqual(server.AVATAR_TEST_RESULTS[result["run_id"]], "pending")
            emit.assert_called_once_with("test_variant", state="idle", variant_index=1, run_id=result["run_id"])
            self.assertFalse(server.avatar_test_play("idle", 2)["ok"])
            self.assertFalse(server.avatar_test_play("idle", -1)["ok"])
            server.AVATAR_TEST_RESULTS.pop(result["run_id"], None)

    def test_host_failure_does_not_leave_pending_run(self):
        rows = [{"key": "idle", "animation_slots": [{"status": "available"}]}]
        before = dict(server.AVATAR_TEST_RESULTS)
        with patch.object(server, "effective_avatar", return_value=({"enabled": True, "asset_directory": "pack"}, None)), \
             patch.object(server, "avatar_pack_status", return_value={"states": rows}), \
             patch.object(server, "animation_rows"), patch.object(server, "_send_avatar_event_with_retry", return_value=False):
            self.assertFalse(server.avatar_test_play("idle", 0)["ok"])
        self.assertEqual(server.AVATAR_TEST_RESULTS, before)


if __name__ == "__main__":
    unittest.main()
