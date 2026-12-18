import sys
import unittest
import time
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from operational_state import project_operational_state


class OperationalProjectionTests(unittest.TestCase):
    def test_distinct_authorities_and_no_private_content(self):
        status = {"timestamp": "2026-12-18T00:00:00Z", "gpu_owner": {"current_gpu_owner": "NONE"},
                  "gpu": {"available": True, "free_gb": 8},
                  "model_memory": {"available": True, "state": "online",
                                   "loaded": [{"name": "model:8b", "size_vram": 123}]},
                  "host_capabilities": {"ollama": {"state": "online", "available": True}}}
        jobs = [{"job_id": "one", "state": "running", "stage": "embedding", "message": "secret"},
                {"job_id": "two", "state": "paused", "stage": "reading"}]
        result = project_operational_state(status, jobs,
            {"state": "answering", "sequence": 4, "message": "private", "chat_id": "private"},
            [{"activity_id": "one", "state": "running", "status_text": "private"}], "now", stale=False)
        self.assertEqual(result["gpu"]["current_gpu_owner"], "NONE")
        self.assertEqual(result["model_residency"]["loaded"][0]["name"], "model:8b")
        self.assertEqual([j["state"] for j in result["jobs"]["items"]], ["running", "paused"])
        self.assertEqual(result["jobs"]["items"][0]["stage"], "embedding")
        self.assertEqual(result["connectivity"]["state"], "unknown")
        self.assertIsNone(result["workspace"]["route"])
        self.assertNotIn("private", str(result))
        self.assertNotIn("secret", str(result))

    def test_missing_and_stale_observations_remain_explicit(self):
        result = project_operational_state({}, [], {}, [], "now", stale=True)
        self.assertEqual(result["telemetry"]["freshness"], "stale")
        self.assertIsNone(result["model_residency"]["available"])
        self.assertEqual(result["services"]["home_health"]["freshness"], "unknown")

    def test_bounded_history_and_untrusted_stage(self):
        result = project_operational_state({}, [{"job_id": str(i), "stage": "private path/file"} for i in range(150)],
                                           {}, [{"activity_id": str(i)} for i in range(150)], "now", stale=False)
        self.assertEqual(len(result["jobs"]["items"]), 100)
        self.assertEqual(len(result["plugin_activity"]["recent"]), 100)
        self.assertIsNone(result["jobs"]["items"][0]["stage"])

    def test_http_projection_uses_cached_observations_without_vault_or_model_reads(self):
        import server
        cached = {"timestamp": "2026-12-18T00:00:00Z", "vault": {"activity": None}}
        with patch.object(server, "STATUS_CACHE", cached), \
             patch.object(server, "STATUS_CACHE_UPDATED_AT", time.monotonic()), \
             patch.object(server, "OPERATIONAL_REFRESHING", True), \
             patch.object(server, "vault_session_status", side_effect=AssertionError("vault scan")), \
             patch.object(server, "ollama_catalog", side_effect=AssertionError("model read")):
            self.assertEqual(server.status_payload(), cached)
            self.assertIsNot(server.status_payload(), cached)
            result = server.operational_state_payload(cached)
        self.assertEqual(result["version"], 1)

    def test_job_refresh_preserves_completion_over_stale_worker_state(self):
        import server
        jobs = {"one": {"state": "complete", "action": "ingest", "started": 1},
                "two": {"state": "running", "action": "ingest", "started": 2}}
        with patch.multiple(server, JOBS=jobs, OPERATIONAL_JOBS=[], OPERATIONAL_OBSERVED="", \
                            OPERATIONAL_UPDATED=0, OPERATIONAL_REFRESHING=True), \
             patch.object(server, "_vault_control_status", return_value={"state": "running", "stage": "reading"}):
            server._refresh_operational_jobs()
            rows = {row["job_id"]: row for row in server.OPERATIONAL_JOBS}
            self.assertEqual(rows["one"]["state"], "complete")
            self.assertEqual(rows["two"]["stage"], "reading")
            self.assertFalse(server.OPERATIONAL_REFRESHING)


if __name__ == "__main__":
    unittest.main()
