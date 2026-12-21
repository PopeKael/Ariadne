import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from avatar_animations import animation_slots, animation_rows, update_animations


class AnimationVariantsTests(unittest.TestCase):
    def test_legacy_migration_and_slot_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "avatar_states.json"
            manifest.write_text(json.dumps({"version": 1, "states": {"idle": "idle.png"},
                                            "animations": {"idle": "idle.webm"}}))
            (root / "idle.webm").write_bytes(b"existing")
            probe = SimpleNamespace(stdout=json.dumps({"streams": [{
                "codec_type": "video", "codec_name": "vp9", "width": 100, "height": 200,
                "tags": {"alpha_mode": "1"}}]}))
            def upload(value):
                return {"filename": value + ".webm",
                        "content_base64": base64.b64encode(b"\x1a\x45\xdf\xa3" + value.encode()).decode()}
            self.assertEqual(animation_slots(json.loads(manifest.read_text()), "idle")[0][0], "idle.webm")
            with patch("avatar_animations.shutil.which", return_value="ffprobe"), \
                 patch("avatar_animations.subprocess.run", return_value=probe):
                update_animations(root, {"idle": [{"saved": "idle.webm"}, upload("second"), upload("third")]}, ["idle"])
            rows = animation_rows(root, [{"key": "idle"}])
            slots = rows[0]["animation_slots"]
            self.assertEqual([slot["status"] for slot in slots], ["available"] * 3)
            update_animations(root, {"idle": [None, {"saved": slots[1]["filename"]}, None]}, ["idle"])
            reloaded = animation_rows(root, [{"key": "idle"}])[0]["animation_slots"]
            self.assertEqual([slot["status"] for slot in reloaded], ["none", "available", "none"])
            update_animations(root, {"idle": [None, None, None]}, ["idle"])
            self.assertEqual(animation_rows(root, [{"key": "idle"}])[0]["playback_mode"], "Static")

    def test_invalid_saved_reference_preserves_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "avatar_states.json"
            original = json.dumps({"version": 1, "states": {}, "animations": {}})
            manifest.write_text(original)
            with self.assertRaises(ValueError):
                update_animations(directory, {"reading": [{"saved": "../other.webm"}]}, ["reading"])
            self.assertEqual(manifest.read_text(), original)


if __name__ == "__main__":
    unittest.main()
