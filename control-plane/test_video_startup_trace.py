import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server
from media_startup_trace import VideoStartupTrace
from media_startup_metrics import process_tree_sample


class VideoStartupTraceTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows process counters')
    def test_process_counters_are_available_for_current_process(self):
        rows = process_tree_sample(os.getpid())['processes']
        own = next(row for row in rows if row['pid'] == os.getpid())
        self.assertGreaterEqual(own['cpu_seconds'], 0)
        self.assertGreaterEqual(own['read_bytes'], 0)

    def test_video_progress_includes_admission_and_distinguishes_http_from_ready(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            trace = VideoStartupTrace()
            trace.mark('host_admission_requested')
            self.assertIn('admission', trace.progress()['stage'])
            trace.health_probe(15)
            self.assertIn('reserve', trace.progress()['stage'])
            trace.mark('gpu_reserve_verified')
            trace.mark('workspace_ready')
            self.assertEqual(trace.progress()['stage'], 'Ready')
            rows = [json.loads(line) for line in trace.path.read_text().splitlines()]
            self.assertEqual([r['phase'] for r in rows][-3:],
                             ['health_ready', 'gpu_reserve_verified', 'workspace_ready'])
            self.assertEqual(trace.path.parent.name, 'video-startup')

    def test_transition_status_exposes_time_before_process_spawn(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'LOCALAPPDATA': directory}):
            trace = VideoStartupTrace()
            trace.mark('host_admission_requested')
            transition = {'current_gpu_owner': 'TRANSITION', 'transition_state': 'HOST_GPU_ADMISSION'}
            with patch.object(server, 'gpu_owner_status', return_value=transition), \
                 patch.object(server, 'GPU_OWNER', 'TRANSITION'), \
                 patch.object(server, 'RENDERER_START_TRACE', trace):
                status = server.wan2gp_status()
            self.assertEqual(status['state'], 'starting')
            self.assertIn('admission', status['startup']['stage'])
            self.assertGreaterEqual(status['startup']['elapsed_seconds'], 0)


if __name__ == '__main__':
    unittest.main()
