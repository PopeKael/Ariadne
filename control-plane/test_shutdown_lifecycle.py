import unittest
import threading
from types import SimpleNamespace
from unittest.mock import patch

import server


class FakeProcess:
    def __init__(self):
        self.terminated = 0
        self.killed = 0
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated += 1
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed += 1
        self.returncode = -9


class ShutdownLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.old_sessions = server.SESSIONS
        self.old_jobs = server.JOBS
        self.old_wsl = server.WSL_SESSION_PROCESSES
        self.old_shutdown_requested = server.SHUTDOWN_REQUESTED
        self.old_idle_shutdown_done = server.IDLE_SHUTDOWN_DONE
        self.old_profile = server.ACTIVE_PROFILE
        self.old_http_server = server.HTTP_SERVER
        self.old_shutdown_status = server.SHUTDOWN_STATUS
        self.old_gateway = server.HTTPS_GATEWAY
        server.SESSIONS = {}
        server.JOBS = {}
        server.WSL_SESSION_PROCESSES = {}
        server.SHUTDOWN_REQUESTED = False
        server.IDLE_SHUTDOWN_DONE = False
        server.ACTIVE_PROFILE = "Interactive AI"
        server.HTTP_SERVER = None
        server.SHUTDOWN_STATUS = {
            "state": "running",
            "message": "Ariadne is running.",
            "started_at": None,
            "completed_at": None,
        }

    def tearDown(self):
        server.SESSIONS = self.old_sessions
        server.JOBS = self.old_jobs
        server.WSL_SESSION_PROCESSES = self.old_wsl
        server.SHUTDOWN_REQUESTED = self.old_shutdown_requested
        server.IDLE_SHUTDOWN_DONE = self.old_idle_shutdown_done
        server.ACTIVE_PROFILE = self.old_profile
        server.HTTP_SERVER = self.old_http_server
        server.SHUTDOWN_STATUS = self.old_shutdown_status
        server.HTTPS_GATEWAY = self.old_gateway

    def test_shutdown_stops_tracked_jobs_and_managed_wsl_helpers(self):
        plugin = FakeProcess()
        wsl = FakeProcess()
        server.SESSIONS["session"] = {"jobs": {"job"}}
        server.JOBS["job"] = {"process": plugin, "state": "running"}
        server.WSL_SESSION_PROCESSES["Ubuntu"] = wsl

        with patch.object(
            server, "_terminate_process", side_effect=lambda process: process.terminate()
        ) as terminate, patch.object(server, "_unload_ollama_models") as unload, patch.object(
            server, "release_workloads"
        ) as release, patch.object(server, "run_readonly") as run_readonly, patch.object(
            server, "_send_avatar_event_with_retry", return_value=True
        ) as avatar_event:
            server.shutdown_all_workloads(stop_server=False)

        self.assertEqual(terminate.call_count, 2)
        self.assertEqual(plugin.terminated, 1)
        self.assertEqual(wsl.terminated, 1)
        self.assertEqual(server.JOBS["job"]["state"], "cancelled")
        self.assertEqual(server.JOBS["job"]["message"], "Cancelled when Ariadne shut down.")
        self.assertEqual(server.SESSIONS, {})
        self.assertEqual(server.WSL_SESSION_PROCESSES, {})
        unload.assert_called_once_with()
        release.assert_called_once_with(force=True)
        run_readonly.assert_called_once_with(["wsl.exe", "--terminate", "Ubuntu"], timeout=30.0)
        self.assertTrue(server.SHUTDOWN_REQUESTED)
        self.assertEqual(server.shutdown_status_payload()["state"], "complete")
        self.assertIn("Ariadne workloads stopped", server.shutdown_status_payload()["message"])
        self.assertEqual(server.ACTIVE_PROFILE, "RUN")
        avatar_event.assert_called_once()

    def test_shutdown_is_idempotent(self):
        process = FakeProcess()
        server.SESSIONS["session"] = {"jobs": {"job"}}
        server.JOBS["job"] = {"process": process, "state": "running"}

        with patch.object(
            server, "_terminate_process", side_effect=lambda process: process.terminate()
        ), patch.object(server, "_unload_ollama_models"), patch.object(server, "release_workloads"):
            server.shutdown_all_workloads(stop_server=False)
            server.shutdown_all_workloads(stop_server=False)

        self.assertEqual(process.terminated, 1)

    def test_shutdown_closes_gateway_admission_before_cleanup(self):
        admissions_closed = threading.Event()
        server.HTTPS_GATEWAY = SimpleNamespace(admissions_closed=admissions_closed)
        server.SESSIONS["home-session"] = {
            "surface": "home", "jobs": set(), "host_model_lease_id": "home-host-lease",
        }
        with patch.object(server, "_send_avatar_event_with_retry", return_value=True), \
             patch.object(server, "host_release_model_lease") as release_model_lease, \
             patch.object(server, "_unload_ollama_models"), \
             patch.object(server, "stop_owned_ollama"), \
             patch.object(server, "release_workloads"):
            server.shutdown_all_workloads(stop_server=False)
        self.assertTrue(admissions_closed.is_set())
        release_model_lease.assert_called_once_with("home-host-lease", server.OLLAMA_URL)

    def test_post_requests_are_rejected_after_shutdown_starts(self):
        class Handler:
            path = "/api/session/start"

            def __init__(self):
                self.response = None

            def send_json(self, payload, status=200):
                self.response = (payload, status)

        server.SHUTDOWN_REQUESTED = True
        handler = Handler()
        server.AriadneHandler.do_POST(handler)
        self.assertEqual(handler.response[1], 503)
        self.assertEqual(handler.response[0]["state"], "stopping")

    def test_vrl_mutations_are_not_forwarded_during_shutdown(self):
        class Handler:
            path = "/vrl/api/v1/references"

            def send_json(self, payload, status=200):
                self.response = (payload, status)

            def vrl_request(self):
                raise AssertionError("Shutdown must prevent forwarding")

        with patch.object(server, "SHUTDOWN_REQUESTED", True):
            for method in (server.AriadneHandler.do_POST, server.AriadneHandler.do_PATCH):
                handler = Handler()
                method(handler)
                self.assertEqual(handler.response[1], 503)
                self.assertEqual(handler.response[0]["state"], "stopping")


if __name__ == "__main__":
    unittest.main()
