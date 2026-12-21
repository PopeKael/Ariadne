import io
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import native_video
import server


class VideoStudioTimingTests(unittest.TestCase):
    def test_playback_duration_uses_wan_grid(self):
        self.assertEqual(native_video.frames_for_playback(5, 8), 41)
        self.assertEqual(native_video.frames_for_playback(5, 16), 81)
        self.assertEqual(native_video.frames_for_playback(1, 1), 1)
        for seconds, fps in [(5, 30), (0, 8), (float('nan'), 8), (5, 0)]:
            with self.assertRaises(ValueError):
                native_video.frames_for_playback(seconds, fps)

    def test_multipart_timing_mode_survives(self):
        raw = (b'--b\r\nContent-Disposition: form-data; name="timing_mode"\r\n\r\nduration\r\n'
               b'--b\r\nContent-Disposition: form-data; name="image"; filename="source.png"\r\n\r\nx\r\n--b--\r\n')
        handler = object.__new__(server.AriadneHandler)
        handler.headers = {'Content-Type': 'multipart/form-data; boundary=b', 'Content-Length': str(len(raw))}
        handler.rfile = io.BytesIO(raw)
        self.assertEqual(handler.read_video_form()['fields']['timing_mode'], 'duration')

    def test_production_duration_reaches_render_without_legacy_minimum(self):
        fields = dict(quality='production', native_controls='1', tier='balanced', aspect='9:16',
                      output_mode='standard', timing_mode='duration', duration='5', fps='8',
                      conditioning='loop', prompt='gentle motion', seed='42')
        config = dict(media_defaults=dict(creator='', project=''), storage=dict(videos='.'))
        with patch.multiple(server, NATIVE_VIDEO_ENABLED=True, RENDERER_GPU_LEASE_ID='lease'), \
             patch.object(server, 'wan2gp_status', return_value={'state': 'online'}), \
             patch.object(server, 'configuration_snapshot', return_value=config), \
             patch.object(server, 'announce_media_lifecycle'), \
             patch.object(server, 'comfy_progress', return_value=nullcontext()), \
             patch.object(native_video, 'render', return_value=Path('clip.mp4')) as render, \
             patch.object(native_video, 'probe', return_value=dict(width=720, height=1280, frames=41)):
            result, status = server._generate_native_video(dict(fields=fields, image=('source.png', b'image')))
            self.assertEqual(status, 200, result)
            options = render.call_args.args[3]
            self.assertEqual((options['width'], options['height'], options['frames'], options['fps']),
                             (384, 640, 41, 8))
            self.assertEqual(options['conditioning'], 'loop')
            self.assertEqual(options['frame_timing'], 'direct')

    def test_new_workflow_releases_lease_after_failure(self):
        body = dict(fields={'timing_mode': 'duration'}, request_id='abc')
        with patch.multiple(server, RENDERER_GPU_LEASE_ID='lease', GPU_OWNER='NONE'), \
             patch.object(server, '_generate_native_video', side_effect=RuntimeError('failed')), \
             patch.object(server, 'stop_wan2gp', return_value={'ok': True}) as stop:
            # The stop operation clears the lease in production.
            def release(**kwargs):
                server.RENDERER_GPU_LEASE_ID = None
                return {'ok': True}
            stop.side_effect = release
            result, _ = server.generate_native_video(body)
            self.assertFalse(result['ok'])
            self.assertIn('released', result['resource_status'])
            self.assertEqual(stop.call_args.kwargs['expected_lease'], 'lease')


if __name__ == '__main__':
    unittest.main()
