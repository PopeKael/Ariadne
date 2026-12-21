import io
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import native_video
import server


class VideoConditioningTests(unittest.TestCase):
    def test_graph_preserves_start_only_and_connects_end_or_loop(self):
        args = ('start.png', 'motion', '', 384, 640, 41, 8, 42, 'test')
        start = native_video.i2v_workflow(*args)
        self.assertEqual(start['12']['class_type'], 'WanImageToVideo')
        self.assertNotIn('end_image', start['12']['inputs'])
        separate = native_video.i2v_workflow(*args, end_image='end.png')
        self.assertEqual(separate['12']['class_type'], 'WanFirstLastFrameToVideo')
        self.assertEqual(separate['12']['inputs']['start_image'], ['1', 0])
        self.assertEqual(separate['12']['inputs']['end_image'], ['18', 0])
        self.assertEqual(separate['18']['inputs']['image'], 'end.png')
        loop = native_video.i2v_workflow(*args, end_image='start.png')
        self.assertEqual(loop['12']['inputs']['end_image'], ['1', 0])
        self.assertNotIn('18', loop)
        with self.assertRaises(ValueError):
            native_video.i2v_workflow('s', '', '', 384, 640, 1, 8, 42, 'test', end_image='s')

    def test_render_uploads_only_required_images(self):
        for mode, expected_uploads in [('start', 1), ('start_end', 2), ('loop', 1)]:
            responses = [json.dumps({'prompt_id': 'abc'}).encode(),
                         json.dumps({'abc': {'outputs': {'17': {'videos': [
                             {'filename': 'clip.mp4', 'type': 'output', 'subfolder': ''}]}}}}).encode(), b'video']
            graphs = []
            def respond(request, **kwargs):
                if getattr(request, 'full_url', '').endswith('/prompt'):
                    graphs.append(json.loads(request.data)['prompt'])
                return io.BytesIO(responses.pop(0))
            with tempfile.TemporaryDirectory() as directory, \
                 patch.object(native_video, 'upload_image', side_effect=['start.png', 'end.png']) as upload, \
                 patch.object(native_video.urllib.request, 'urlopen', side_effect=respond), \
                 patch.object(native_video, 'windows_free_commit', return_value=None):
                options = dict(prompt='motion', width=384, height=640, frames=41, fps=8, seed=42,
                               frame_timing='direct', conditioning=mode)
                native_video.render('http://localhost', b'start', '.png', options, Path(directory),
                                    end_image=(b'end', '.webp') if mode == 'start_end' else None)
                self.assertEqual(upload.call_count, expected_uploads)
                if mode == 'start_end':
                    upload.assert_any_call('http://localhost', b'end', '.webp')
                self.assertEqual(graphs[0]['12']['class_type'],
                                 'WanImageToVideo' if mode == 'start' else 'WanFirstLastFrameToVideo')

    def test_multipart_keeps_conditioning_and_native_controls(self):
        boundary = 'test-boundary'
        parts = []
        for key, value in dict(conditioning='start_end', native_controls='1',
                               tier='balanced', output_mode='crop').items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        for key, name in [('image', 'start.png'), ('end_image', 'end.webp')]:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{name}"\r\n\r\n'.encode()
                         + b'bytes\r\n')
        body = b''.join(parts) + f'--{boundary}--\r\n'.encode()
        handler = object.__new__(server.AriadneHandler)
        handler.headers = {'Content-Type': f'multipart/form-data; boundary={boundary}', 'Content-Length': str(len(body))}
        handler.rfile = io.BytesIO(body)
        result = handler.read_video_form()
        self.assertEqual(result['fields'], dict(conditioning='start_end', native_controls='1',
                                                tier='balanced', output_mode='crop'))
        self.assertEqual(result['image'], ('start.png', b'bytes'))
        self.assertEqual(result['end_image'], ('end.webp', b'bytes'))

    def test_server_validates_and_passes_end_frame(self):
        fields = dict(quality='draft', aspect='9:16', native_controls='1', tier='balanced',
                      output_mode='native', frames='41', fps='8', prompt='motion', conditioning='start_end')
        body = dict(fields=fields, image=('start.png', b'start'), end_image=('end.webp', b'end'))
        config = dict(media_defaults=dict(creator='', project=''), storage=dict(videos='.'))
        with patch.multiple(server, NATIVE_VIDEO_ENABLED=True, RENDERER_GPU_LEASE_ID='lease'), \
             patch.object(server, 'wan2gp_status', return_value={'state': 'online'}), \
             patch.object(server, 'configuration_snapshot', return_value=config), \
             patch.object(server, 'announce_media_lifecycle'), \
             patch.object(server, 'comfy_progress', return_value=nullcontext()), \
             patch.object(native_video, 'render', return_value=Path('clip.mp4')) as render, \
             patch.object(native_video, 'probe', return_value=dict(width=384, height=640, frames=41)):
            result, status = server.generate_native_video(body)
            self.assertEqual(status, 200, result)
            self.assertEqual(render.call_args.kwargs['end_image'], (b'end', '.webp'))
            self.assertEqual(render.call_args.args[3]['conditioning'], 'start_end')
            render.reset_mock()
            del body['end_image']
            self.assertNotEqual(server.generate_native_video(body)[1], 200)
            fields.update(quality='quick')
            self.assertNotEqual(server.generate_native_video(body)[1], 200)
            fields.update(quality='draft', conditioning='loop', frames='1')
            self.assertNotEqual(server.generate_native_video(body)[1], 200)
            render.assert_not_called()


if __name__ == '__main__':
    unittest.main()
