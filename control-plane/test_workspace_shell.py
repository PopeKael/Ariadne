from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

import server


ROOT = Path(__file__).resolve().parent


class WorkspaceShellTests(unittest.TestCase):
    def test_all_primary_pages_use_the_shared_shell(self):
        for filename in (
            "home.html",
            "create.html",
            "image.html",
            "sequence.html",
            "plugins.html",
            "workshop.html",
            "model-lab.html",
            "configuration.html",
            "configuration-avatar.html",
            "index.html",
        ):
            with self.subTest(filename=filename):
                html = (ROOT / filename).read_text(encoding="utf-8")
                self.assertIn('<link rel="stylesheet" href="/page-shell.css">', html)
                self.assertIn('<script src="/page-shell.js"></script>', html)

    def test_navigation_and_workspace_boundaries_are_explicit(self):
        shell = (ROOT / "page-shell.js").read_text(encoding="utf-8")
        create = (ROOT / "create.html").read_text(encoding="utf-8")
        image = (ROOT / "image.html").read_text(encoding="utf-8")
        music = (ROOT / "music.html").read_text(encoding="utf-8")
        sequence = (ROOT / "sequence.html").read_text(encoding="utf-8")
        workshop = (ROOT / "workshop.html").read_text(encoding="utf-8")
        model_lab = (ROOT / "model-lab.html").read_text(encoding="utf-8")
        model_lab_js = (ROOT / "model-lab.js").read_text(encoding="utf-8")
        plugins = (ROOT / "plugins.html").read_text(encoding="utf-8")
        for label in ("Home", "Create", "Tools", "Workshop", "Model Lab", "System"):
            self.assertIn(f'"{label}"', shell)
        self.assertNotIn('["Setup","/configuration"', shell)
        self.assertIn('href="/configuration">Open Setup', (ROOT / "index.html").read_text(encoding="utf-8"))
        self.assertIn('"/configuration/avatar"', shell)
        self.assertIn("Image", create)
        self.assertIn("Music", create)
        self.assertIn("Music Studio", create)
        self.assertIn("music-provider-select", create)
        self.assertIn("Video", create)
        self.assertIn("Speech Studio", create)
        self.assertIn('href="/speech"', create)
        self.assertNotIn("Create with the machine you own.", create)
        self.assertIn("Image Studio", create)
        self.assertIn("Visual Reference Library", create)
        self.assertIn("Start process", create)
        self.assertIn("Stop process", create)
        self.assertIn('href="/image"', create)
        self.assertIn('id="music-provider-select"', create)
        self.assertIn('id="music-start"', create)
        self.assertIn("Generate image", image)
        self.assertIn("Production project", image)
        self.assertIn("Accept image into project", image)
        self.assertIn("Local Song Generator", music)
        self.assertIn("Generate candidate", music)
        self.assertIn("Accept music into project", music)
        self.assertIn("SEQUENCE PROJECTS", sequence)
        self.assertIn("Project workspace", sequence)
        self.assertIn("What comes next", sequence)
        self.assertIn("Dedicated process", image)
        self.assertIn("Start process", image)
        for label in ("768 × 768", "1024 × 1024", "720 × 1280", "1080 × 1920", "1280 × 720", "1920 × 1080"):
            self.assertIn(label, image)
        self.assertNotIn("832 × 832", image)
        self.assertIn("Lifecycle", create)
        css = (ROOT / "workspace.css").read_text(encoding="utf-8")
        self.assertIn(".create-page .image-card{grid-column:auto}", css)
        self.assertIn(".image-page .production-grid{grid-template-columns:minmax(0,1fr)}", css)
        self.assertIn(".sequence-dashboard{display:grid", css)
        self.assertNotIn('href="http://localhost:8766/"', create)
        self.assertNotIn("http://localhost:8766", (ROOT / "app.js").read_text(encoding="utf-8"))
        self.assertIn("Model Lab", workshop)
        self.assertIn("Open Model Lab", workshop)
        self.assertIn("CONTROLLED BENCHMARK HARNESS", model_lab)
        self.assertIn('id="lab-model-select"', model_lab)
        self.assertIn('id="lab-context"', model_lab)
        self.assertIn('id="lab-run"', model_lab)
        self.assertIn("Reviewable history", model_lab)
        self.assertIn("two canonical Markdown files", model_lab)
        self.assertIn("unchanged canonical pair and order", model_lab)
        self.assertIn("modelLabExportName(latestRun, \"Answer\")", model_lab_js)
        self.assertIn("modelLabExportName(latestRun, \"Full Run\")", model_lab_js)
        for field in ("recorded_at", "filenamePart", "created:", "provider_runtime:", "reasoning_mode:", "run_id:", "ensureHistoryControls", "Current benchmark", "LEGACY / PRE-FREEZE"):
            self.assertIn(field, model_lab_js)
        self.assertNotIn("ariadne-${latestRun.run_id.slice(0, 8)}", model_lab_js)
        model_lab_css = (ROOT / "model-lab.css").read_text(encoding="utf-8")
        self.assertIn(".benchmark-body{grid-template-columns:minmax(0,1fr) minmax(0,1fr)", model_lab_css)
        self.assertIn("overflow-wrap:anywhere", model_lab_css)
        self.assertIn("overflow:auto", model_lab_css)
        self.assertIn("LM Studio", workshop)
        self.assertIn("Tools &amp; Plugins", plugins)

    @patch.object(server, "LOCAL_HTTP_ONLY", True)
    def test_workspace_routes_and_assets_are_served(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.AriadneHandler)
        try:
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://localhost:{httpd.server_port}"

            def get(path: str):
                with urllib.request.urlopen(base + path, timeout=5) as response:
                    return response.status, response.headers["Content-Type"], response.read()

            with patch.object(server, "_expire_sessions"):
                for path in ("/create", "/image", "/music", "/sequence", "/workshop", "/model-lab"):
                    status, content_type, body = get(path)
                    self.assertEqual(status, 200)
                    self.assertIn("text/html", content_type)
                    self.assertIn(b"page-shell.js", body)
                for path in ("/page-shell.js", "/create.js", "/image.js", "/music.js", "/sequence.js", "/workshop.js", "/model-lab.js"):
                    status, content_type, _ = get(path)
                    self.assertEqual(status, 200)
                    self.assertIn("text/javascript", content_type)
                status, content_type, _ = get("/model-lab.css")
                self.assertEqual(status, 200)
                self.assertIn("text/css", content_type)

            expected = {"ok": True, "active_model": "test-model", "models": []}
            with patch.object(server, "_expire_sessions"), patch.object(server, "model_control_payload", return_value=expected):
                status, content_type, body = get("/api/model-control")
                self.assertEqual(status, 200)
                self.assertIn("application/json", content_type)
                self.assertEqual(json.loads(body), expected)

            status, content_type, body = get("/api/model-lab")
            self.assertEqual(status, 200)
            self.assertIn("application/json", content_type)
            lab = json.loads(body)
            self.assertEqual(lab["default_profile"], "long-document")
            self.assertTrue(lab["controls"]["conversation_history"] is False)

            status, content_type, body = get("/api/music/provider/status")
            self.assertEqual(status, 200)
            self.assertIn("application/json", content_type)
            music = json.loads(body)
            self.assertEqual(music["default_provider"], "ariadne-local")
            providers = {provider["id"]: provider for provider in music["providers"]}
            self.assertIn("launchable", providers["ariadne-local"])
            self.assertTrue(providers["suno-web"]["launchable"])
            self.assertTrue(music["output_root"].endswith("Downloads\\Music"))
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
