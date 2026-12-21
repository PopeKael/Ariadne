"""Avatar pack animation associations and validated imports."""
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

MAX_WEBM = 64 * 1024 * 1024


def animation_rows(directory, rows):
    root = Path(directory)
    try:
        mapping = json.loads((root / "avatar_states.json").read_text(encoding="utf-8")).get("animations", {})
    except (OSError, ValueError, AttributeError):
        mapping = {}
    if not isinstance(mapping, dict):
        mapping = {}
    for row in rows:
        name = mapping.get(row["key"])
        safe = isinstance(name, str) and Path(name).name == name and name.lower().endswith(".webm")
        row["animation"] = name if safe else None
        row["animation_status"] = ("available" if (root / name).is_file() else "missing") if safe else ("invalid" if name else "none")
        row["playback_mode"] = "Animated" if row["animation_status"] == "available" else "Static"
    return rows


def update_animations(directory, changes, states):
    if not changes:
        return
    if not isinstance(changes, dict) or not set(changes).issubset(states):
        raise ValueError("Invalid animation state.")
    root = Path(directory).resolve()
    manifest = root / "avatar_states.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    animations = dict(data.get("animations") or {})
    staged = []
    for state, item in changes.items():
        if item is None:
            animations.pop(state, None)
            continue
        if not isinstance(item, dict) or not str(item.get("filename", "")).lower().endswith(".webm"):
            raise ValueError("Select a transparent VP9 WebM.")
        try:
            payload = base64.b64decode(item.get("content_base64", ""), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Invalid WebM upload.") from exc
        if not payload.startswith(b"\x1a\x45\xdf\xa3") or len(payload) > MAX_WEBM:
            raise ValueError("WebM must be valid and no larger than 64 MiB.")
        probe = shutil.which("ffprobe")
        if not probe:
            raise ValueError("FFprobe is required to validate WebM uploads.")
        with tempfile.NamedTemporaryFile(dir=root, suffix=".webm", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
        try:
            result = subprocess.run([probe, "-v", "error", "-show_streams", "-of", "json", str(temporary)],
                                    capture_output=True, text=True, timeout=30, check=True)
            streams = json.loads(result.stdout).get("streams", [])
            video = next((s for s in streams if s.get("codec_type") == "video"), {})
            tags = {k.lower(): v for k, v in video.get("tags", {}).items()}
            if video.get("codec_name") != "vp9" or str(tags.get("alpha_mode")) != "1":
                raise ValueError("WebM must contain VP9 video with transparency.")
            if not 0 < video.get("width", 0) <= 4096 or not 0 < video.get("height", 0) <= 4096:
                raise ValueError("Unsupported WebM dimensions.")
            name = f"ariadne_{state}_{hashlib.sha256(payload).hexdigest()[:16]}.webm"
            staged.append((temporary, root / name))
            animations[state] = name
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            temporary.unlink(missing_ok=True)
            for source, _ in staged:
                source.unlink(missing_ok=True)
            raise ValueError(str(exc)) from exc
    try:
        for source, target in staged:
            os.replace(source, target)
        data["animations"] = animations
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as handle:
            temporary_manifest = Path(handle.name)
            json.dump(data, handle, indent=2)
            handle.write("\n")
        os.replace(temporary_manifest, manifest)
    finally:
        for source, _ in staged:
            source.unlink(missing_ok=True)
