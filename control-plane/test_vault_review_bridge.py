import unittest
import json
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import vault_review_bridge as bridge


class ReviewBridgeTests(unittest.TestCase):
    def test_leaving_review_releases_presentation_without_acknowledging_or_cancelling(self):
        entered, release = threading.Event(), threading.Event()
        payload = {"report": {"title": "Fixture", "operation_status": "complete"}}

        class Process:
            @property
            def stdout(self):
                entered.set()
                release.wait(5)
                return [json.dumps(payload) + "\n"]

            @staticmethod
            def wait():
                return 0

        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            with bridge._lock:
                bridge._jobs.clear()
            events = []
            notify = lambda *args: events.append(args)
            with patch.object(bridge, "command", return_value=([], {})), \
                 patch.object(bridge.subprocess, "Popen", return_value=Process()):
                job_id = bridge.start((), "a" * 64, "retain", on_job_state=notify)
                self.assertTrue(entered.wait(5))
                bridge.release_presentation(job_id, notify)
                self.assertEqual(bridge.status(job_id)["state"], "running")
                release.set()
                for _ in range(200):
                    if bridge.status(job_id)["state"] != "running":
                        break
                    time.sleep(0.01)
            result = bridge.status(job_id)
            self.assertEqual(result["state"], "complete")
            self.assertNotIn("acknowledged_at", result)
            self.assertEqual([event[1] for event in events], ["working", "idle"])
            bridge.JOB_DIR = None

    def test_refresh_after_core_restart_reports_interruption_and_can_acknowledge(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            job_id = "8" * 32
            try:
                bridge._save_job(job_id, {"job_id": job_id, "key": "a" * 64, "action": "discard",
                                          "state": "running", "message": "Checking snapshots 45/97"})
                with bridge._lock:
                    bridge._jobs.clear()
                result = bridge.status(job_id)
                self.assertEqual(result["state"], "error")
                self.assertNotIn("45/97", result["message"])
                self.assertIn("restarted", result["message"])
                self.assertIsNotNone(bridge.acknowledge(job_id)["acknowledged_at"])
            finally:
                bridge.JOB_DIR = None
                with bridge._lock:
                    bridge._jobs.clear()

    def test_windows_replace_retries_and_progress_failure_does_not_abandon_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            real_replace = bridge.os.replace
            calls = []
            def sharing_violation_once(source, destination):
                calls.append(1)
                if len(calls) == 1:
                    raise PermissionError("temporary sharing violation")
                return real_replace(source, destination)
            try:
                with patch.object(bridge.os, "replace", side_effect=sharing_violation_once):
                    bridge._save_job("1" * 32, {"state": "running"})
                self.assertEqual(len(calls), 2)
                save = bridge._save_job
                writes = []
                def fail_progress_once(job_id, value):
                    writes.append(1)
                    if len(writes) == 2:
                        raise PermissionError("temporary progress failure")
                    return save(job_id, value)
                class Process:
                    stdout = [json.dumps({"report": {"operation_status": "complete"}}) + "\n"]
                    @staticmethod
                    def wait():
                        return 0
                with patch.object(bridge, "_save_job", side_effect=fail_progress_once), \
                     patch.object(bridge, "command", return_value=([], {})), \
                     patch.object(bridge.subprocess, "Popen", return_value=Process()):
                    job_id = bridge.start((), "a" * 64, "retain")
                    for _ in range(100):
                        result = bridge.status(job_id)
                        if result["state"] != "running":
                            break
                        time.sleep(0.01)
                self.assertEqual(result["state"], "complete")
            finally:
                bridge.JOB_DIR = None
                with bridge._lock:
                    bridge._jobs.clear()

    def test_rejects_invalid_input(self):
        for key, action in [("../source", "archive"), ("a" * 64, "delete")]:
            with self.assertRaises(ValueError):
                bridge.start((), key, action)
        with self.assertRaisesRegex(ValueError, "confirmation"):
            bridge.start((), "a" * 64, "discard")

    def test_discard_redacts_only_matching_historical_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            try:
                old = {"job_id": "1" * 32, "key": "a" * 64, "action": "retry", "state": "warning",
                       "title": "Synthetic private title", "report": {"error": "Synthetic private content"}}
                other = {"job_id": "2" * 32, "key": "b" * 64, "state": "complete", "report": {"title": "Other"}}
                bridge._save_job(old["job_id"], old)
                bridge._save_job(other["job_id"], other)
                bridge._redact_discarded_jobs("a" * 64, "3" * 32)
                redacted = bridge.status(old["job_id"])
                self.assertNotIn("Synthetic private", json.dumps(redacted))
                self.assertEqual(bridge.status(other["job_id"]), other)
            finally:
                bridge.JOB_DIR = None

    def test_discard_history_cleanup_can_be_retried_before_acknowledgement(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            job_id = "4" * 32
            job = {"job_id": job_id, "key": "a" * 64, "action": "discard", "state": "warning",
                   "report": {"operation_status": "warning", "local_history_cleanup_pending": True,
                              "additional_action_required": True}}
            bridge._save_job(job_id, job)
            try:
                with patch.object(bridge, "_redact_discarded_jobs") as redact:
                    recovered = bridge.acknowledge(job_id)
                redact.assert_called_once_with("a" * 64, job_id)
                self.assertTrue(recovered["cleanup_recovered"])
                self.assertNotIn("acknowledged_at", recovered)
                self.assertEqual(recovered["report"]["operation_status"], "complete")
                self.assertIsNotNone(bridge.acknowledge(job_id)["acknowledged_at"])
            finally:
                bridge.JOB_DIR = None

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
            ready = []
            acknowledged = bridge.acknowledge(job_id, lambda *args: ready.append(args))
            self.assertIsNotNone(acknowledged["acknowledged_at"])
            self.assertEqual(bridge.status(job_id)["report"], payload["report"])
            self.assertEqual(ready, [("idle", "Vault review ready for the next document.")])
            bridge.JOB_DIR = None

    def test_two_consecutive_operations_acknowledge_and_reset_avatar(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            with bridge._lock:
                bridge._jobs.clear()
            titles = ["First document", "Second document"]
            payloads = [{"report": {"title": title, "action": "retain",
                                    "operation_status": "complete", "review_resolved": True}}
                        for title in titles]

            class Process:
                def __init__(self, payload):
                    self.stdout = [json.dumps(payload) + "\n"]

                @staticmethod
                def wait():
                    return 0

            activity = []
            with patch.object(bridge, "command", return_value=([], {})), \
                 patch.object(bridge.subprocess, "Popen", side_effect=[Process(item) for item in payloads]):
                for number, title in enumerate(titles, start=1):
                    job_id = bridge.start((), f"{number:x}" * 64, "retain", lambda *args: activity.append(args))
                    for _ in range(100):
                        result = bridge.status(job_id)
                        if result["state"] != "running":
                            break
                        time.sleep(0.01)
                    self.assertEqual(result["report"]["title"], title)
                    self.assertIsNotNone(bridge.acknowledge(job_id,
                        lambda *args: activity.append(args))["acknowledged_at"])
                    self.assertEqual(bridge.status(job_id)["report"]["title"], title)
            self.assertEqual([state for state, _ in activity],
                             ["working", "success", "idle", "working", "success", "idle"])
            bridge.JOB_DIR = None

    def test_duplicate_submission_is_blocked_until_active_operation_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            bridge.configure_job_dir(folder)
            entered, release = threading.Event(), threading.Event()
            payload = {"report": {"title": "Example", "action": "retain", "operation_status": "complete"}}

            class Process:
                def __init__(self):
                    self.stdout = self.lines()

                def lines(self):
                    entered.set()
                    release.wait(1)
                    yield json.dumps(payload) + "\n"

                @staticmethod
                def wait():
                    return 0

            try:
                with patch.object(bridge, "command", return_value=([], {})), \
                     patch.object(bridge.subprocess, "Popen", return_value=Process()):
                    job_id = bridge.start((), "a" * 64, "retain")
                    self.assertTrue(entered.wait(1))
                    with self.assertRaisesRegex(RuntimeError, "already running"):
                        bridge.start((), "b" * 64, "archive")
                    release.set()
                    for _ in range(100):
                        result = bridge.status(job_id)
                        if result["state"] != "running":
                            break
                        time.sleep(0.01)
                    self.assertEqual(result["state"], "complete")
            finally:
                release.set()
                bridge.JOB_DIR = None
if __name__ == "__main__":
    unittest.main()
