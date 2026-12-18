"""Read-only application shell preview. No connection to production services."""
import argparse
import datetime
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1] / "control-plane"
sys.path.insert(0, str(ROOT))
from operational_state import project_operational_state
ROUTES = {
    "/": "index.html", "/home": "home.html", "/chat": "chat.html",
    "/plugins": "plugins.html", "/about": "about.html",
    "/knowledge-vault": "knowledge-vault.html", "/configuration": "configuration.html",
    "/camera-console": "camera-console.html", "/news-service": "news-service.html",
    "/create": "create.html", "/image": "image.html", "/music": "music.html",
    "/sequence": "sequence.html", "/speech": "speech.html", "/workshop": "workshop.html",
    "/model-lab": "model-lab.html", "/system-details": "index.html",
    "/configuration/avatar": "configuration-avatar.html", "/rabbit-hole": "rabbit-hole.html",
    "/watchlist": "watchlist.html",
}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml"}


class PreviewHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            fixtures = {
                "/api/status": {
                    "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    "deployment": {"display": "DEV PREVIEW", "transition_state": "ready"},
                    "native_runtime": {"state": "ready"},
                    "gpu_owner": {"current_gpu_owner": "NONE", "transition_state": "IDLE"},
                    "gpu": {"available": False}, "vault": {"activity": {"state": "completed"}},
                },
                "/api/model-control": {"ok": True, "active_model": "Preview model",
                                       "models": [], "loaded": [], "provider_id": "preview"},
                "/api/plugins": {"plugins": [
                    {"plugin_id": "cleanup", "name": "Filing Assistant", "status": "healthy",
                     "enabled": True, "has_settings": True, "settings": {"route": "/configuration"}},
                    {"plugin_id": "knowledge-vault", "name": "Knowledge Vault", "status": "healthy",
                     "enabled": True, "has_ui": True, "ui": {"route": "/knowledge-vault", "label": "Open"}},
                ], "activity": {"recent": []}},
            }
            fixtures["/api/status"]["operational_state"] = project_operational_state(
                {"timestamp": fixtures["/api/status"]["timestamp"], "selected_chat_model": "Preview model"},
                [{"job_id": "preview", "state": "paused", "stage": "reading"}],
                {"state": "idle", "sequence": 1}, [], datetime.datetime.now(datetime.timezone.utc).isoformat(), stale=False)
            self.send_payload(json.dumps(fixtures.get(path, {})).encode(), "application/json")
            return
        filename = ROUTES.get(path, path.removeprefix("/"))
        target = ROOT / filename
        if "/" in filename or "\\" in filename or target.suffix not in TYPES or not target.is_file():
            self.send_error(404)
            return
        if path not in ROUTES and target.suffix == ".html":
            self.send_error(404)
            return
        self.send_payload(target.read_bytes(), TYPES[target.suffix])

    def send_payload(self, payload, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        self.send_error(405, "Read-only preview")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    print(f"Shell preview at http://127.0.0.1:{args.port}/about", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), PreviewHandler).serve_forever()
