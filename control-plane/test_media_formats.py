import unittest
from fractions import Fraction
from pathlib import Path
import tempfile

import media_formats as formats
import native_video
from image_jobs import event_progress


class FormatTests(unittest.TestCase):
    def test_all_image_and_video_ratios_are_exact_and_aligned(self):
        for ratio, (a, b) in formats.RATIOS.items():
            for model in ('sdxl-base-1.0', 'pony-v6-xl'):
                for size in formats.image_options(model)[ratio]:
                    self.assertEqual(Fraction(size['width'], size['height']), Fraction(a, b))
                    self.assertEqual(size['width'] % 8, 0)
                    self.assertEqual(size['height'] % 8, 0)
            for mode in ('production', 'draft', 'quick'):
                for size in formats.video_options(mode)[ratio]:
                    self.assertEqual(size['width'] % 32, 0)
                    self.assertEqual(size['height'] % 32, 0)
                    self.assertEqual(Fraction(size['output_width'], size['output_height']), Fraction(a, b))
                    if (mode, ratio) != ('production', '16:9'):
                        self.assertEqual(Fraction(size['width'], size['height']), Fraction(a, b))

    def test_wan_production_baseline_and_ltx_minimum_graph(self):
        self.assertEqual(formats.video_preset('production', '16:9'),
                         dict(width=640, height=384, output_width=1280, output_height=720))
        graph = native_video.ltx_workflow('source.png', 'motion', '', 512, 288, 9, 42, 'test')
        self.assertEqual(graph['2']['inputs']['ckpt_name'], 'ltx-video-2b-v0.9.5.safetensors')
        self.assertEqual(graph['6']['inputs']['length'], 9)
        self.assertEqual(graph['12']['inputs']['fps'], 24)
        with self.assertRaises(ValueError): native_video.ltx_workflow('s', '', '', 512, 288, 10, 0, 'x')
        with self.assertRaises(ValueError): formats.video_preset('quick', 'bad')
        self.assertEqual(event_progress({'type':'executing','data':{'prompt_id':'p','node':'11'}}, 'p', 'ltx')['stage'], 'Decoding video')

    def test_ltx_availability_requires_both_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertFalse(formats.ltx_available(root))
            for path in formats.ltx_assets(root):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertTrue(formats.ltx_available(root))
