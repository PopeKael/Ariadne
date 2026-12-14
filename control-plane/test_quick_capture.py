from __future__ import annotations

import sys
import tempfile
import json
import threading
import unittest
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, r"D:\Downloads\KnowledgeVault\00_System")

from quick_capture import BANGKOK_TZ, render_note, save_to_inbox
from vault_rebuild import source_record
from integrate_rebuild import file_sources
import server


class QuickCaptureTests(unittest.TestCase):
    def test_capture_is_filed_and_normal_manifest_sees_scalar_metadata_and_original_tags(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temporary:
            vault = Path(temporary)
            (vault / "Inbox").mkdir()
            original = "Keep this **Markdown** and [the link](https://example.com/a?x=1#part).\n\nSecond paragraph."
            saved = save_to_inbox(vault, {
                "title": "A useful note: café?",
                "content": original,
                "source_url": "https://example.com/source?ref=home#section",
                "purpose_tags": ["knowledge", "task"],
                "subject_tags": ["vault design", "knowledge"],
            })

            path = vault / saved["inbox_path"]
            self.assertTrue(path.is_file())
            note = path.read_text(encoding="utf-8")
            self.assertTrue(note.endswith(original))
            self.assertIn('purpose_tags:\n  - "knowledge"\n  - "task"', note)
            self.assertIn('tags:\n  - "knowledge"\n  - "task"\n  - "vault design"', note)
            self.assertIn("[the link](https://example.com/a?x=1#part)", note)

            record = source_record(vault, "Inbox", path)
            self.assertEqual(record["title"], "A useful note: café?")
            self.assertEqual(record["canonical_url"], "https://example.com/source?ref=home")
            self.assertEqual(record["chronology"]["created_or_captured"]["value"], saved["created_at"])
            self.assertEqual(path.read_text(encoding="utf-8"), note)

            movement = file_sources(
                vault, [record],
                {record["stable_source_id"]: {"outcome": {"relative_path": saved["inbox_path"], "status": "accepted"}}},
                vault / "Reports" / "daily-movement.json", {})
            processed = vault / movement[0]["new_path"]
            self.assertEqual(processed.relative_to(vault).as_posix(), saved["inbox_path"].replace("Inbox/", "Processed/"))
            self.assertEqual(processed.read_text(encoding="utf-8"), note)

    def test_collision_gets_a_new_filename_without_overwriting_existing_note(self):
        fixed = datetime(2026, 12, 14, 12, 30, 0, tzinfo=BANGKOK_TZ)
        filename, _, _ = render_note({"title": "Same title", "content": "First."}, now=fixed)
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            inbox = vault / "Inbox"
            inbox.mkdir()
            (inbox / filename).write_text("Existing note", encoding="utf-8")
            saved = save_to_inbox(vault, {"title": "Same title", "content": "Second."}, now=fixed)
            self.assertTrue((vault / saved["inbox_path"]).is_file())
            self.assertNotEqual(saved["inbox_path"], "Inbox/" + filename)
            self.assertEqual((inbox / filename).read_text(encoding="utf-8"), "Existing note")

    def test_invalid_purpose_tag_is_rejected_before_filing(self):
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            (vault / "Inbox").mkdir()
            with self.assertRaisesRegex(ValueError, "Unknown purpose tag"):
                save_to_inbox(vault, {"content": "Note", "purpose_tags": ["automatic-routing"]})
            self.assertEqual(list((vault / "Inbox").iterdir()), [])

    def test_http_endpoint_confirms_a_note_in_the_configured_vault(self):
        with tempfile.TemporaryDirectory() as temporary:
            vault = Path(temporary)
            (vault / "Inbox").mkdir()
            previous_root, previous_events = server.VAULT_ROOT, server.HOME_EVENTS_PATH
            server.VAULT_ROOT = vault
            server.HOME_EVENTS_PATH = vault / "Journal" / "Ariadne Home Events.md"
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                request = Request(
                    f"http://127.0.0.1:{httpd.server_address[1]}/api/home/quick-capture",
                    data=json.dumps({
                        "title": "HTTP capture", "content": "Saved through the homepage endpoint.",
                        "purpose_tags": ["calendar"], "subject_tags": ["follow-up"],
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"}, method="POST")
                with urlopen(request, timeout=5) as response:
                    result = json.loads(response.read().decode("utf-8"))
                self.assertTrue(result["ok"])
                self.assertTrue((vault / result["inbox_path"]).is_file())
                note = (vault / result["inbox_path"]).read_text(encoding="utf-8")
                self.assertIn('purpose_tags:\n  - "calendar"', note)
                self.assertIn('tags:\n  - "calendar"\n  - "follow-up"', note)
            finally:
                httpd.shutdown()
                httpd.server_close()
                server.VAULT_ROOT, server.HOME_EVENTS_PATH = previous_root, previous_events


if __name__ == "__main__":
    unittest.main()
