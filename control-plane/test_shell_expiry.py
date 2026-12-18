import http.client
import threading
import time
import unittest
from unittest.mock import patch

import server


class SessionSweepNavigationTests(unittest.TestCase):
    def test_expired_active_job_is_not_swept(self):
        with patch.object(server, "SESSIONS", {"owner": {"last_seen": 0}}), \
             patch.object(server, "JOBS", {"job": {"session_id": "owner", "state": "running"}}), \
             patch.object(server.threading, "Thread") as worker:
            server._schedule_session_expiry()
            worker.assert_not_called()

    def test_stalled_session_cleanup_does_not_block_workspace_documents(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()

        def slow_sweep():
            entered.set()
            release.wait(5)
            finished.set()

        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with patch.object(server, "LOCAL_HTTP_ONLY", True), \
                 patch.object(server, "SESSIONS", {"expired": {"last_seen": 0}}), \
                 patch.object(server, "_expire_sessions", side_effect=slow_sweep) as sweep:
                try:
                    for route in ("/home", "/chat", "/create", "/knowledge-vault", "/configuration",
                                  "/plugins", "/workshop", "/model-lab", "/system-details", "/about"):
                        connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=2)
                        started = time.monotonic()
                        connection.request("GET", route)
                        response = connection.getresponse()
                        self.assertEqual(response.status, 200)
                        self.assertIn(b"/page-shell.js", response.read())
                        self.assertLess(time.monotonic() - started, 2)
                        connection.close()
                    self.assertTrue(entered.is_set())
                    sweep.assert_called_once()
                finally:
                    release.set()
                    self.assertTrue(finished.wait(3))
                    self.assertTrue(server._SESSION_SWEEP_LOCK.acquire(timeout=3))
                    server._SESSION_SWEEP_LOCK.release()
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
