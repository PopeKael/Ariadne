"""Identity verification must retain health semantics and log unexpected failures."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server


class IdentityImportFailureTests(unittest.TestCase):
    def test_failure_is_logged_once_and_recovery_allows_new_log(self):
        with patch.object(server, "_identity_failure_signature", None), \
             patch.object(server, "_home_mcp", side_effect=TypeError("test failure")) as load, \
             patch.object(server.STARTUP_TRACE, "event") as event:
            self.assertEqual(server.home_identity_kernel_status()["state"], "unavailable")
            server.home_identity_kernel_metadata()
            event.assert_called_once()
            self.assertEqual(event.call_args.kwargs["error_type"], "TypeError")
            load.side_effect = None
            load.return_value.identity_system_prefix.return_value = (
                "identity", {"version": "1.0.0", "source": "test.md"})
            self.assertEqual(server.home_identity_kernel_status()["state"], "loaded")
            load.side_effect = TypeError("test failure")
            server.home_identity_kernel_metadata()
            self.assertEqual(event.call_count, 2)


if __name__ == "__main__":
    unittest.main()
