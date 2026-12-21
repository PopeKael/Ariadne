import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import nullcontext
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import media_formats as formats
import native_video
import server


class NativeControlsTests(unittest.TestCase):
    def test_all_named_tiers_and_output_choices(self):
        expected = {
            '16:9': [(512, 288), (640, 384), (768, 432)],
            '9:16': [(288, 512), (384, 640), (448, 800)],
            '2:3': [(384, 576), (512, 768), (640, 960)],
            '3:2': [(576, 384), (768, 512), (960, 640)],
            '4:3': [(512, 384), (640, 480), (768, 576)],
            '3:4': [(384, 512), (480, 640), (576, 768)],
            '1:1': [(384, 384), (512, 512), (640, 640)],
        }
        tiers = formats.wan_tier_options()
        self.assertEqual(set(tiers), set(expected))
        for ratio, sizes in expected.items():
            a, b = formats.RATIOS[ratio]
            self.assertEqual([s['label'] for s in tiers[ratio]], ['Rough Draft', 'Balanced', 'Quality'])
            for tier, (w, h) in zip(tiers[ratio], sizes):
                self.assertEqual((tier['width'], tier['height']), (w, h))
                for output in ('native', 'crop', 'standard'):
                    plan = formats.wan_tier_plan(ratio, tier['tier'], output)
                    self.assertEqual((plan['width'], plan['height']), (w, h))
                    if output == 'native':
                        self.assertEqual((plan['output_width'], plan['output_height']), (w, h))
                        self.assertIsNone(plan['crop'])
                    else:
                        self.assertEqual(Fraction(plan['output_width'], plan['output_height']), Fraction(a, b))
                    self.assertEqual(plan['scale'], output == 'standard')
        with self.assertRaises(ValueError):
            formats.wan_tier_plan('9:16', 'unknown', 'native')
        with self.assertRaises(ValueError):
            formats.wan_tier_plan('unknown', 'rough', 'native')

    def test_catalogue_alignment_and_crops(self):
        catalogue = formats.wan_native_options()
        self.assertEqual(set(catalogue), set(formats.RATIOS))
        for ratio, sizes in catalogue.items():
            a, b = formats.RATIOS[ratio]
            for size in sizes:
                w, h, crop = size['width'], size['height'], size['crop']
                self.assertEqual((w % 16, h % 16), (0, 0))
                self.assertEqual(Fraction(crop['width'], crop['height']), Fraction(a, b))
                self.assertLessEqual(crop['x'] + crop['width'], w)
                self.assertLessEqual(crop['y'] + crop['height'], h)
                self.assertEqual((crop['x'] % 2, crop['y'] % 2), (0, 0))
        self.assertIn('49 frames', catalogue['3:2'][0]['evidence'])
        self.assertEqual(catalogue['9:16'][-1]['evidence'], 'Experimental')

    def test_portrait_native_crop_and_standard(self):
        native = formats.wan_native_plan('9:16', 1, 'native')
        self.assertEqual((native['output_width'], native['output_height']), (384, 640))
        self.assertIsNone(native['crop'])
        cropped = formats.wan_native_plan('9:16', 1, 'crop')
        self.assertEqual(cropped['crop'], dict(width=360, height=640, x=12, y=0))
        self.assertFalse(cropped['scale'])
        scaled = formats.wan_native_plan('9:16', 3, 'standard')
        self.assertEqual(scaled['crop'], dict(width=432, height=768, x=8, y=16))
        self.assertEqual((scaled['output_width'], scaled['output_height']), (720, 1280))
        self.assertTrue(scaled['scale'])
        self.assertIsNone(formats.wan_native_plan('9:16', 2, 'crop')['crop'])
        for args in [('bad', 0, 'native'), ('9:16', -1, 'native'),
                     ('9:16', 99, 'native'), ('9:16', 0, 'bad')]:
            with self.assertRaises(ValueError):
                formats.wan_native_plan(*args)

    def test_graph_accepts_wan_16_grid_and_selected_playback_rate(self):
        graph = native_video.i2v_workflow('source.png', 'motion', '', 432, 768, 41, 8, 42, 'test')
        self.assertEqual(graph['12']['inputs']['length'], 41)
        self.assertEqual(graph['16']['inputs']['fps'], 8)
        with self.assertRaises(ValueError):
            native_video.i2v_workflow('s', '', '', 430, 768, 41, 8, 42, 'test')
        with self.assertRaises(ValueError):
            native_video.i2v_workflow('s', '', '', 432, 768, 40, 8, 42, 'test')

    def test_server_uses_explicit_frames_and_preserves_legacy(self):
        body = dict(fields=dict(quality='production', aspect='9:16', native_controls='1',
                    tier='balanced', output_mode='crop', frames='41', fps='8', duration='5',
                    prompt='motion', seed='42'), image=('source.png', b'image'))
        config = dict(media_defaults=dict(creator='', project=''), storage=dict(videos='.'))
        with patch.multiple(server, NATIVE_VIDEO_ENABLED=True, RENDERER_GPU_LEASE_ID='lease'), \
             patch.object(server, 'wan2gp_status', return_value={'state': 'online'}), \
             patch.object(server, 'configuration_snapshot', return_value=config), \
             patch.object(server, 'announce_media_lifecycle'), \
             patch.object(server, 'comfy_progress', return_value=nullcontext()), \
             patch.object(native_video, 'render', return_value=Path('clip.mp4')) as render, \
             patch.object(native_video, 'probe', return_value=dict(width=360, height=640, frames=41)):
            result, status = server.generate_native_video(body)
            self.assertEqual(status, 200, result)
            options = render.call_args.args[3]
            self.assertEqual((options['width'], options['height'], options['frames'], options['fps']),
                             (384, 640, 41, 8))
            self.assertEqual(options['frame_timing'], 'direct')
            self.assertFalse(render.call_args.kwargs['upscale'])
            body['fields'] = dict(quality='production', aspect='16:9', duration='5', fps='16', prompt='motion')
            with patch.object(native_video, 'probe', return_value=dict(width=1280, height=720, frames=81, duration=5)):
                result, status = server.generate_native_video(body)
            self.assertEqual(status, 200, result)
            self.assertEqual(render.call_args.args[3]['frames'], 81)
            self.assertEqual(render.call_args.args[3]['width'], 640)
            self.assertTrue(render.call_args.kwargs['upscale'])

    def test_invalid_advanced_requests_never_render(self):
        with patch.multiple(server, NATIVE_VIDEO_ENABLED=True, RENDERER_GPU_LEASE_ID='lease'), \
             patch.object(server, 'wan2gp_status', return_value={'state': 'online'}), \
             patch.object(server, 'announce_media_lifecycle'), patch.object(native_video, 'render') as render:
            for change in [dict(quality='quick'), dict(size_index='-1'), dict(output_mode='bad'),
                           dict(frames='40'), dict(fps='0')]:
                fields = dict(quality='draft', aspect='9:16', native_controls='1', size_index='1',
                              output_mode='native', frames='41', fps='8', prompt='motion')
                fields.update(change)
                _, status = server.generate_native_video(dict(fields=fields, image=('s.png', b'image')))
                self.assertNotEqual(status, 200)
            render.assert_not_called()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_cpu_crop_and_direct_frame_timing(self):
        # Synthetic CPU video stands in for ComfyUI output. No model is loaded.
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=c=blue:s=384x640:r=8', '-frames:v', '5',
                            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(source)], check=True)
            for mode, expected in [('native', (384, 640)), ('crop', (360, 640)), ('standard', (720, 1280))]:
                responses = [json.dumps({'name': 'source.png'}).encode(),
                             json.dumps({'prompt_id': 'abc'}).encode(),
                             json.dumps({'abc': {'outputs': {'17': {'videos': [
                                 {'filename': 'clip.mp4', 'subfolder': '', 'type': 'output'}]}}}}).encode(),
                             source.read_bytes()]
                graphs = []
                def respond(request, **kwargs):
                    if getattr(request, 'full_url', '').endswith('/prompt'):
                        graphs.append(json.loads(request.data)['prompt'])
                    return io.BytesIO(responses.pop(0))
                plan = formats.wan_native_plan('9:16', 1, mode)
                options = dict(prompt='motion', width=384, height=640, frames=5, fps=8, seed=42,
                               frame_timing='direct', crop=plan['crop'])
                with patch.object(native_video.urllib.request, 'urlopen', side_effect=respond), \
                     patch.object(native_video, 'windows_free_commit', return_value=None):
                    target = native_video.render('http://localhost', b'image', '.png', options, Path(directory) / mode,
                        upscale=plan['scale'], output_size=(plan['output_width'], plan['output_height']))
                metadata = native_video.probe(target)
                self.assertEqual((metadata['width'], metadata['height']), expected)
                self.assertEqual((metadata['frames'], metadata['fps']), (5, 8))
                self.assertEqual(graphs[0]['16']['inputs']['fps'], 8)
                self.assertEqual(graphs[0]['12']['inputs']['length'], 5)


if __name__ == '__main__':
    unittest.main()
