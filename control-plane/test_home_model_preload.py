from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server


class DemandDrivenModelTests(unittest.TestCase):
    def test_empty_residency_is_online(self):
        catalog = {"available": True, "models": [{"name": server.HOME_CHAT_MODEL}],
                   "loaded": [], "loaded_details": []}
        with patch.object(server, "ollama_catalog", return_value=catalog), \
             patch.object(server, "ollama_chat_endpoint_status", return_value=(True, "ready")):
            status = server.ollama_status()
        self.assertTrue(status["available"])
        self.assertEqual(status["state"], "online")
        self.assertEqual(status["loaded"], [])

    def test_idle_monitor_does_not_admit_a_model(self):
        with patch.object(server, "SHUTDOWN_REQUESTED", False), \
             patch.object(server, "GPU_OWNER", "NONE"), \
             patch.object(server, "GPU_VAULT_RESERVATION", None), \
             patch.object(server, "ollama_update_in_progress", return_value=False), \
             patch.object(server, "observe_ollama_runtime_identity", return_value=(False, {})), \
             patch.object(server, "ollama_status", return_value={"available": True}), \
             patch.object(server, "release_idle_ollama_models", return_value={"unloaded": []}), \
             patch.object(server, "inference_lease") as admit:
            self.assertEqual(server.monitor_ollama_models()["state"], "nominal")
            admit.assert_not_called()

    def test_recovery_reclaims_service_without_admission(self):
        with patch.object(server, "SHUTDOWN_REQUESTED", False), \
             patch.object(server, "GPU_OWNER", "NONE"), \
             patch.object(server, "GPU_VAULT_RESERVATION", None), \
             patch.object(server, "ollama_update_in_progress", return_value=False), \
             patch.object(server, "observe_ollama_runtime_identity", return_value=(True, {})), \
             patch.object(server, "ollama_status", side_effect=[{"available": False}, {"available": True}]), \
             patch.object(server, "start_owned_ollama") as ensure, \
             patch.object(server, "release_idle_ollama_models", return_value={"unloaded": []}), \
             patch.object(server, "inference_lease") as admit:
            self.assertEqual(server.monitor_ollama_models()["state"], "nominal")
            ensure.assert_called_once()
            admit.assert_not_called()

    def test_idle_session_restoration_does_not_admit(self):
        with patch.object(server, "host_acquire_model_lease") as admit, \
             patch.dict(server.ARIADNE_DELEGATION, {"suspended_home_sessions": [{"session_id": "x"}]}):
            self.assertEqual(server.restore_home_session_model_leases(), 0)
            admit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
