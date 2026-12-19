import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import native_video
from image_jobs import ImageJobs, event_progress


class MediaAcceptanceTests(unittest.TestCase):
    def test_duration_uses_native_rate_and_wan_frame_alignment(self):
        self.assertEqual(native_video.frames_for_duration(5), 81)
        for seconds in (1, 2.25, 3, 5):
            frames = native_video.frames_for_duration(seconds)
            self.assertEqual((frames - 1) % 4, 0)
            self.assertGreaterEqual(frames / native_video.NATIVE_FPS, seconds)

    def test_video_nodes_and_foreign_events(self):
        self.assertEqual(event_progress({'type':'executing','data':{'prompt_id':'x','node':'15'}}, 'x', 'video')['stage'], 'Decoding video')
        self.assertEqual(event_progress({'type':'progress','data':{'prompt_id':'other','value':1,'max':2}}, 'x', 'video'), {})

    def test_archive_reconnect_and_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            jobs = ImageJobs('video', archive=directory)
            entered = threading.Event()
            def generate(body, on_progress):
                on_progress(stage='Submitting video workflow')
                entered.set()
                body['_cancel_event'].wait(2)
                return {'ok': False, 'message':'Stopped'}, 409
            jobs.start({'request_id':'a'*32}, generate)
            self.assertTrue(entered.wait(1))
            self.assertTrue(jobs.cancel('a'*32))
            for _ in range(200):
                if (Path(directory) / ('a'*32 + '.json')).exists():
                    break
                time.sleep(.01)
            restored = ImageJobs('video', archive=directory).snapshot('a'*32)
            self.assertEqual(restored['state'], 'cancelled')
            self.assertTrue(restored['stage_timings'])
            self.assertFalse(jobs.cancel('a'*32))
            self.assertEqual(jobs.start({'request_id':'../bad'}, generate)[1], 400)

    def test_probe_reports_encoded_metadata(self):
        payload = {'streams':[{'codec_type':'video','width':1280,'height':720,'avg_frame_rate':'30/1','nb_frames':'152','duration':'5.066667'}]}
        with patch('native_video.shutil.which', return_value='ffprobe'), patch('native_video.subprocess.run') as run:
            run.return_value.stdout = json.dumps(payload)
            result = native_video.probe('clip.mp4')
        self.assertEqual(result['aspect_ratio'], '16:9')
        self.assertFalse(result['audio_present'])
        self.assertEqual(result['frames'], 152)
