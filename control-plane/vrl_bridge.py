"""Ariadne adapter for the loopback VRL service and Comfy image conditioning."""
import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import uuid

BASE = os.environ.get("ARIADNE_VRL_URL", "http://127.0.0.1:18791").rstrip("/")
MAX_RESPONSE = 34 * 1024 * 1024


def request(path, method="GET", data=None, content_type=None):
    u = urlsplit(BASE)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or u.path or u.query or u.fragment:
        raise ValueError("VRL URL must be a loopback HTTP origin.")
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"Content-Type": content_type} if content_type else {})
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
    if not re.fullmatch(rf"/(?:app\.js|style\.css|api/v1/(?:info|assets(?:/{ident}(?:/(?:content|thumbnail|history))?)?|references(?:/{ident}(?:/history)?)?))?", target):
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
