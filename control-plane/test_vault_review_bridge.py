import unittest
import json
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import vault_review_bridge as bridge


class ReviewBridgeTests(unittest.TestCase):
    def test_rejects_invalid_input(self):
        for key, action in [("../source", "archive"), ("a" * 64, "delete")]:
            with self.assertRaises(ValueError):
                bridge.start((), key, action)

    def test_list_cache_and_invalidation(self):
        bridge.invalidate()
        with patch.object(bridge, "read", return_value=[{"key": "a"}]) as read:
            self.assertEqual(bridge.listing(()), [{"key": "a"}])
            bridge.listing(())
            self.assertEqual(read.call_count, 1)
            bridge.invalidate()
            bridge.listing(())
            self.assertEqual(read.call_count, 2)
        bridge.invalidate()

    def test_final_job_and_report_survive_bridge_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            payload = {"report": {"title": "Example", "action": "archive",
                                  "operation_status": "complete", "review_resolved": True}}

            class Process:
                stdout = [json.dumps(payload) + "\n"]

                @staticmethod
                def wait():
                    return 0

            activity = []
            with patch.object(bridge, "command", return_value=([], {})), \
                 patch.object(bridge.subprocess, "Popen", return_value=Process()):
                job_id = bridge.start((), "a" * 64, "archive", lambda *args: activity.append(args))
            for _ in range(100):
                result = bridge.status(job_id)
                if result["state"] != "running":
                    break
                time.sleep(0.01)
            self.assertEqual(result["report"]["title"], "Example")
            self.assertTrue((Path(folder) / (job_id + ".json")).is_file())
            with bridge._lock:
                bridge._jobs.clear()
            self.assertEqual(bridge.status(job_id)["report"], payload["report"])
            self.assertEqual(activity[0][0], "working")
            self.assertEqual(activity[-1][0], "success")
            bridge.JOB_DIR = None
if __name__ == "__main__":
    unittest.main()
