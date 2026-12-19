import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from image_startup_trace import ImageStartupTrace
from native_media import HostMediaProcess


class ImageStartupTraceTests(unittest.TestCase):
    def test_observed_milestones_and_health_are_recorded_once(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            trace = ImageStartupTrace()
            log = Path(directory) / 'native.log'
            log.write_bytes(b'old output\n')
            trace.log_path, trace.offset = log, log.stat().st_size
            with log.open('ab') as output:
                output.write(b'Device: cuda:0 AMD\nImport times for custom nodes:\nStarting server\n')
            trace.observe_log()
            trace.observe_log()
            trace.health_probe(2500, TimeoutError())
            trace.health_probe(12)
            trace.health_probe(10)
            rows = [json.loads(line) for line in trace.path.read_text().splitlines()]
            phases = [row['phase'] for row in rows]
            self.assertEqual(phases.count('gpu_device_reported'), 1)
            self.assertEqual(phases.count('health_ready'), 1)
            self.assertIn('custom_nodes_reported', phases)
            self.assertEqual(rows[-1]['detail']['probes'], 2)
            self.assertEqual(rows[-1]['detail']['max_probe_ms'], 2500)
            self.assertTrue(trace.done.is_set())

    def test_exit_detail_is_preserved_across_polls(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            trace = ImageStartupTrace()
            with patch('native_media._request_host_model', side_effect=[
                    {'pid': 123}, {'state': 'stopped', 'detail': 'PID 123, code 0x00000000'}]) as request:
                process = HostMediaProcess('lease', 'http://localhost', startup_trace=trace)
                self.assertEqual(process.poll(), 1)
                self.assertEqual(process.poll(), 0)
            self.assertIn('0x00000000', process.exit_detail)
            self.assertEqual(request.call_count, 2)
            rows = [json.loads(line) for line in trace.path.read_text().splitlines()]
            self.assertEqual(sum(row['phase'] == 'host_process_exited' for row in rows), 1)

    def test_log_failure_does_not_block_startup(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            trace = ImageStartupTrace()
            trace.path = Path(directory)  # Opening a directory for append fails.
            trace.mark('test')
            trace.health_probe(1)
            self.assertTrue(trace.done.is_set())


if __name__ == '__main__':
    unittest.main()
