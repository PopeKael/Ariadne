"""Ariadne adapter for the loopback VRL service and Comfy image conditioning."""
import json
import os
import re
import atexit
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import uuid

BASE = os.environ.get("ARIADNE_VRL_URL", "http://127.0.0.1:18791").rstrip("/")
MAX_RESPONSE = 36 * 1024 * 1024
_lock = threading.Lock()
_child = None


def _ready():
    try:
        with urllib.request.urlopen(BASE + "/api/v1/info", timeout=1) as response:
            info = json.load(response)
        return info.get("service") == "visual-reference-library" and info.get("api_version") == 1
    except (OSError, ValueError):
        return False


def _stop_owned():
    global _child
    if _child is not None and _child.poll() is None:
        _child.terminate()
        try:
            _child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _child.kill()
    _child = None


atexit.register(_stop_owned)


def ensure_running():
    """Reuse an independent service, or launch one owned by this core."""
    global _child
    if _ready():
        return
    with _lock:
        if _ready():
            return
        u = urlsplit(BASE)
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or u.path or u.query or u.fragment:
            raise ValueError("VRL URL must be a loopback HTTP origin.")
        root = Path(os.environ.get("ARIADNE_VRL_ROOT") or Path(__file__).resolve().parents[2] / "VRL").resolve()
        if not (root / "vrl" / "server.py").is_file():
            raise OSError("VRL checkout not found. Set ARIADNE_VRL_ROOT.")
        if _child is None or _child.poll() is not None:
            data = Path(os.environ.get("ARIADNE_VRL_DATA") or root / "data").resolve()
            data.mkdir(parents=True, exist_ok=True)
            executable = Path(sys.executable)
            if os.name == "nt" and executable.name.lower() == "pythonw.exe":
                console = executable.with_name("python.exe")
                if console.is_file():
                    executable = console
            command = [str(executable), "-m", "vrl.server", "--data", str(data), "--port", str(u.port or 80)]
            config = root / "config.local.json"
            if config.is_file():
                command += ["--config", str(config)]
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            with (data / "service.log").open("ab") as log:
                _child = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL,
                                          stdout=log, stderr=log, creationflags=flags)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if _ready():
                return
            if _child.poll() is not None:
                break
            time.sleep(0.2)
        raise OSError("VRL did not become ready. Check the service.log in its data directory.")


def unavailable_page():
    return b"""<!doctype html><html lang="en"><meta charset="utf-8">
<title>VRL unavailable</title><body style="background:#101923;color:#e4edf4;font:16px system-ui;padding:24px">
<h2>Visual Reference Library is unavailable</h2>
<p>Check the VRL checkout and its data directory service.log. Ariadne will retry when you reload.</p>
<a style="color:#7ddbc5" href="./">Retry library</a></body></html>"""


def request(path, method="GET", data=None, content_type=None, request_id=None):
    u = urlsplit(BASE)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or u.path or u.query or u.fragment:
        raise ValueError("VRL URL must be a loopback HTTP origin.")
    ensure_running()
    headers = {"Content-Type": content_type} if content_type else {}
    if request_id:
        headers["X-VRL-Request-ID"] = request_id
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        response = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        payload = response.read(MAX_RESPONSE + 1)
        if len(payload) > MAX_RESPONSE:
            raise ValueError("VRL response exceeds size limit.")
        return response.status, response.headers.get("Content-Type", "application/octet-stream"), payload


def proxy_path(path):
    parsed = urlsplit(path)
    if not parsed.path.startswith("/vrl/"):
        raise ValueError("Invalid VRL path.")
    target = "/" + parsed.path.removeprefix("/vrl/")
    ident = r"[0-9a-f-]{36}"
    if not re.fullmatch(rf"/(?:app\.js|characters\.js|style\.css|reference-viewer\.(?:js|css)|api/v1/(?:info|inspect|operations|assets(?:/{ident}(?:/(?:content|thumbnail|history))?)?|references(?:/{ident}(?:/history)?)?|characters(?:/{ident}(?:/sources)?)?|character-templates(?:/[a-z][a-z0-9_-]{{0,63}})?))?", target):
        raise ValueError("Unknown VRL route.")
    return target + ("?" + parsed.query if parsed.query else "")


def approved_image(ident):
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", str(ident)):
        raise ValueError("Invalid reference asset ID.")
    status, _, raw = request("/api/v1/assets/" + ident)
    if status != 200 or not json.loads(raw).get("approved"):
        raise ValueError("Select an approved VRL asset.")
    status, mime, data = request("/api/v1/assets/" + ident + "/content")
    if status != 200 or mime not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError("Reference image is unavailable.")
    return mime, data


def upload_comfy(ident, engine):
    mime, data = approved_image(ident)
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]
    boundary = "vrl-" + uuid.uuid4().hex
    name = "vrl-" + ident + ext
    prefix = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\n"
              f"Content-Type: {mime}\r\n\r\n").encode()
    payload = prefix + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(engine + "/upload/image", data=payload,
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=30) as response:
        result = json.load(response)
    filename = str(result.get("name") or "")
    subfolder = str(result.get("subfolder") or "")
    if not filename or any(p in (".", "..") for p in (subfolder + "/" + filename).split("/")):
        raise ValueError("Invalid engine upload response.")
    return (subfolder + "/" if subfolder else "") + filename
