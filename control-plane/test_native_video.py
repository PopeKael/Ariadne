import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import native_video
from native_media import HostMediaProcess, release_comfy_models


class NativeVideoTests(unittest.TestCase):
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
            self.assertEqual(json.loads(target.with_suffix('.json').read_text())['workflow'], 'wan-2.2-ti2v-5b')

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
