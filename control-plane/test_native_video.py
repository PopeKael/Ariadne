import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import native_video
from native_media import HostMediaProcess, release_comfy_models


class NativeVideoTests(unittest.TestCase):
    def test_startup_watchdog_allows_slow_progress_and_bounds_inactivity(self):
        with tempfile.TemporaryDirectory() as directory:
            process = object.__new__(HostMediaProcess)
            process.log_path = Path(directory) / 'comfy.log'
            process.log_path.write_text('[INFO] Device: cuda:0 AMD Radeon\n', encoding='utf-8')
            process.log_offset = 0
            process.started_at = time.monotonic() - 1000
            process.startup_stage = 'Launching the managed Python process'
            self.assertEqual(process.startup_progress()['stage'], 'Initializing the AMD GPU backend')
            self.assertIsNone(process.startup_timeout_reason(1800, 900))
            old = time.time() - 950
            os.utime(process.log_path, (old, old))
            self.assertIn('no startup log activity', process.startup_timeout_reason(1800, 900))
            process.started_at = time.monotonic() - 1900
            self.assertIn('startup limit', process.startup_timeout_reason(1800, 900))

    def test_graph_validates_geometry(self):
        with self.assertRaises(ValueError):
            native_video.ti2v_workflow('source.png', '', '', 255, 256, 8, 16, 42, 'test')

    def test_render_saves_video_and_provenance(self):
        responses = [json.dumps({'name': 'source.png'}).encode(),
                     json.dumps({'prompt_id': 'abc'}).encode(),
                     json.dumps({'abc': {'outputs': {'12': {'videos': [
                         {'filename': 'clip.mp4', 'subfolder': '', 'type': 'output'}]}}}}).encode(),
                     b'video']
        with tempfile.TemporaryDirectory() as directory, patch.object(
                native_video.urllib.request, 'urlopen', side_effect=lambda *a, **k: io.BytesIO(responses.pop(0))):
            target = native_video.render('http://localhost', b'image', '.png',
                dict(prompt='motion', width=256, height=256, frames=9, fps=16, seed=42), Path(directory))
            self.assertEqual(target.read_bytes(), b'video')
            self.assertEqual(json.loads(target.with_suffix('.json').read_text())['workflow'], 'wan-2.2-i2v-a14b-q4-k-m')

    def test_i2v_uses_matching_gguf_and_loras(self):
        graph = native_video.i2v_workflow('source.png', 'motion', '', 576, 384, 49, 16, 42, 'test')
        self.assertEqual(graph['4']['inputs']['unet_name'], native_video.I2V_HIGH)
        self.assertEqual(graph['5']['inputs']['unet_name'], native_video.I2V_LOW)
        self.assertEqual(graph['3']['inputs']['vae_name'], native_video.I2V_VAE)
        self.assertEqual(graph['14']['inputs']['start_at_step'], 2)
        self.assertEqual(graph['16']['inputs']['fps'], 16)

    def test_commit_pressure_stops_before_submitting(self):
        stopped = unittest.mock.Mock()
        with patch('native_video.windows_free_commit', return_value=1024**3), patch('native_video.upload_image') as upload:
            with self.assertRaisesRegex(RuntimeError, 'commit headroom'):
                native_video.render('http://localhost', b'image', '.png', {}, Path('.'), on_memory_pressure=stopped)
        stopped.assert_called_once()
        upload.assert_not_called()

    def test_ti2v_graph_uses_single_model_and_matching_vae(self):
        graph = native_video.ti2v_workflow('source.png', 'motion', '', 256, 256, 9, 16, 42, 'test')
        self.assertEqual(graph['3']['inputs']['vae_name'], native_video.TI2V_VAE)
        self.assertEqual(graph['4']['inputs']['unet_name'], native_video.TI2V_MODEL)
        self.assertEqual(graph['7']['class_type'], 'Wan22ImageToVideoLatent')
        self.assertEqual(graph['12']['class_type'], 'SaveVideo')
        self.assertEqual(graph['12']['inputs']['codec'], 'auto')

    def test_owned_process_stops_through_host(self):
        with patch('native_media._request_host_model', side_effect=[{'pid': 123}, {'state': 'running'}, {'state': 'stopped'}]) as request:
            process = HostMediaProcess('lease', 'http://localhost')
            self.assertIsNone(process.poll())
            process.terminate()
            self.assertEqual(process.poll(), 0)
            self.assertEqual([call.args[0] for call in request.call_args_list],
                             ['start_media_process', 'status_media_process', 'stop_media_process'])

    def test_release_requires_host_verification(self):
        verify = unittest.mock.Mock(side_effect=[RuntimeError('reserve'), {'ok': True}])
        with patch('native_media.urllib.request.urlopen'), patch('native_media.time.sleep'):
            self.assertEqual(release_comfy_models('http://localhost', verify), {'ok': True})
        self.assertEqual(verify.call_count, 2)

    def test_failed_capacity_check_does_not_publish_video(self):
        responses = [json.dumps({'name': 'source.png'}).encode(),
                     json.dumps({'prompt_id': 'abc'}).encode(),
                     json.dumps({'abc': {'outputs': {'12': {'videos': [{'filename': 'clip.mp4'}]}}}}).encode()]
        with tempfile.TemporaryDirectory() as directory, patch.object(
                native_video.urllib.request, 'urlopen', side_effect=lambda *a, **k: io.BytesIO(responses.pop(0))):
            with self.assertRaises(RuntimeError):
                native_video.render('http://localhost', b'image', '.png',
                    dict(prompt='motion', width=256, height=256, frames=9, fps=16, seed=42),
                    Path(directory), before_save=lambda: (_ for _ in ()).throw(RuntimeError('reserve')))
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
