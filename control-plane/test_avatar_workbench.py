import unittest
from unittest.mock import patch, MagicMock
import avatar_workbench as workbench


class WorkbenchAccessTests(unittest.TestCase):
    def test_ready_avoids_starting_duplicate(self):
        with patch.object(workbench, "ready", return_value=True), patch.object(workbench.subprocess, "run") as run:
            result = workbench.start()
            self.assertTrue(result["ok"])
            self.assertEqual(result["url"], workbench.URL)
            run.assert_not_called()

    def test_start_uses_fixed_launcher(self):
        completed = MagicMock(returncode=0)
        with patch.object(workbench, "ready", side_effect=[False, True]), \
             patch.object(workbench.Path, "is_file", return_value=True), \
             patch.object(workbench.subprocess, "run", return_value=completed) as run:
            result = workbench.start()
            self.assertTrue(result["ok"])
            args = run.call_args.args[0]
            self.assertEqual(args[-3:], ["-App", "Workbench", "-NoBrowser"])
            self.assertEqual(args[args.index("-File") + 1], str(workbench.ROOT / "toolchain/launch-studio.ps1"))

    def test_old_or_unavailable_service_is_reported(self):
        completed = MagicMock(returncode=0)
        with patch.object(workbench, "ready", return_value=False), \
             patch.object(workbench.Path, "is_file", return_value=True), \
             patch.object(workbench.subprocess, "run", return_value=completed):
            self.assertFalse(workbench.start()["ok"])


if __name__ == "__main__":
    unittest.main()
