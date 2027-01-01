import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from report_restart_timing import restart_report


class RestartObservabilityTests(unittest.TestCase):
    def test_correlates_host_restart_and_core_shutdown(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            run = base / "startup" / "run"
            run.mkdir(parents=True)
            def write(name, records):
                (run / name).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            write("host.jsonl", [
                {"phase":"core_spawn_end", "wall_time_unix_ms":1000, "detail":{"pid":1}},
                {"phase":"core_spawn_end", "wall_time_unix_ms":5000, "detail":{"pid":2}},
                {"phase":"core_ready", "wall_time_unix_ms":7000, "detail":{"pid":2}},
            ])
            write("core-1-old.jsonl", [
                {"pid":1, "phase":"shutdown_requested", "wall_time_unix_ms":1500},
                {"pid":1, "phase":"shutdown_finished", "wall_time_unix_ms":4500,
                 "detail":{"duration_ms":3000,"state":"complete"}},
                {"pid":1, "phase":"shutdown_sessions_end", "status":"ready", "detail":{"duration_ms":2500}},
            ])
            write("core-2-new.jsonl", [
                {"pid":2, "phase":"startup_bind_listener_end", "status":"ready", "detail":{"duration_ms":20}},
            ])
            (base / "host.log").write_text("[2.000] restart requested\n", encoding="utf-8")
            report = "\n".join(restart_report(base))
            self.assertIn("request to core ready: 5.000 s", report)
            self.assertIn("Previous core shutdown: 3.000 s", report)
            self.assertIn("Core shutdown request to new core ready: 5.500 s", report)
            self.assertIn("Shutdown finished to new spawn: 0.500 s", report)
            self.assertIn("shutdown_sessions_end: 2500.0 ms", report)
            self.assertIn("startup_bind_listener_end: 20.0 ms", report)

    def test_following_sync_does_not_block_caller(self):
        import server
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def blocked(_):
            entered.set()
            release.wait(5)
            finished.set()
            return {"ok":True}
        with patch.object(server, "_sync_following_shared_config", side_effect=blocked):
            try:
                server._start_following_config_sync()
                self.assertTrue(entered.wait(2))
                self.assertFalse(finished.is_set())
            finally:
                release.set()
                self.assertTrue(finished.wait(2))


if __name__ == "__main__":
    unittest.main()
