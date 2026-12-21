import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import image_jobs
import media_assets
import server


class VideoOperationalTests(unittest.TestCase):
    def test_sampling_keeps_the_authoritative_node_and_steps(self):
        message = {'type': 'progress', 'data': {'prompt_id': 'job', 'value': 2, 'max': 4}}
        self.assertEqual(image_jobs.event_progress(message, 'job', 'video', '14'),
                         {'stage': 'Sampling low noise', 'step': 2, 'total_steps': 4})
        self.assertEqual(image_jobs.event_progress(message, 'other', 'video', '14'), {})

    def test_video_activity_and_terminal_states(self):
        def generate(body, progress):
            progress(stage='Sampling high noise', step=1, total_steps=2)
            progress(stage='Sampling high noise', step=2, total_steps=2)
            progress(stage='Scaling video', step=None, total_steps=None)
            progress(stage='Releasing GPU resources', step=None, total_steps=None)
            return {'ok': True}, 200

        with patch.object(server, '_generate_video_with_release', side_effect=generate), \
             patch.object(server, 'queue_media_avatar') as publish:
            events = []
            self.assertEqual(server.generate_native_video({'fields': {}}, lambda **v: events.append(v))[1], 200)
            messages = [call.args for call in publish.call_args_list]
            self.assertIn(('working', 'Video · Sampling high noise · 2/2'), messages)
            self.assertIn(('working', 'Video · Upscaling video'), messages)
            self.assertEqual(messages[-1], ('success', 'Video complete'))
            self.assertFalse(server.VIDEO_ACTIVITY_ACTIVE)
            self.assertTrue(events)

        cancelled = threading.Event()
        cancelled.set()
        with patch.object(server, '_generate_video_with_release', return_value=({'ok': False}, 500)), \
             patch.object(server, 'queue_media_avatar') as publish:
            server.generate_native_video({'_cancel_event': cancelled}, lambda **_: None)
            self.assertEqual(publish.call_args.args, ('warning', 'Video cancelled'))

    def test_lifecycle_cannot_replace_active_video_progress(self):
        with patch.object(server, 'VIDEO_ACTIVITY_ACTIVE', True), \
             patch.object(server.threading, 'Thread') as thread:
            server.announce_media_lifecycle('Video', 'READY', 'Generic')
            thread.assert_not_called()

    def test_navigation_idle_restores_current_video_stage(self):
        with patch.multiple(server, VIDEO_ACTIVITY_ACTIVE=True, VIDEO_ACTIVITY_STATUS='Video · Decoding video'), \
             patch.object(server, 'queue_media_avatar') as publish:
            self.assertTrue(server.emit_state('idle'))
            publish.assert_called_once_with('working', 'Video · Decoding video')

    def test_download_headers_preserve_stored_filename_and_preview_ranges(self):
        name = 'ariadne-Ariadne-20261221T092902467181Z-30a031b8.mp4'
        self.assertIn(f'filename="{name}"', media_assets.attachment_disposition(name))
        self.assertIn('%C3%A9', media_assets.attachment_disposition('café.png'))
        self.assertNotIn('\n', media_assets.attachment_disposition('bad\r\nname.png'))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / name
            path.write_bytes(b'0123456789')
            for download in (False, True):
                handler = object.__new__(server.AriadneHandler)
                handler.headers = {'Range': 'bytes=2-5'}
                handler.wfile = io.BytesIO()
                headers = {}
                handler.send_response = lambda status: self.assertEqual(status, 206)
                handler.send_header = lambda key, value: headers.update({key: value})
                handler.end_headers = lambda: None
                handler.send_audio_file(path, download=download)
                self.assertEqual(handler.wfile.getvalue(), b'2345')
                self.assertEqual('Content-Disposition' in headers, download)
                if download:
                    self.assertIn(f'filename="{name}"', headers['Content-Disposition'])


if __name__ == '__main__':
    unittest.main()
