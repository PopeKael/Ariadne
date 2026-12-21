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


def host_playback_status():
    """Return the last Host-reported rendered mode."""
    root = Path(os.environ.get("LOCALAPPDATA", ".")) / "Ariadne"
    try:
        with (root / "host.log").open("rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 131072))
            lines = log.read().decode("utf-8", errors="replace").splitlines()
        for line in reversed(lines):
            if "avatar playback status: " in line:
                return json.loads(line.split("avatar playback status: ", 1)[1])
    except (OSError, ValueError):
        pass
    return None


def animation_rows(directory, rows):
    root = Path(directory)
    try:
        manifest = json.loads((root / "avatar_states.json").read_text(encoding="utf-8"))
        mapping = manifest.get("animations", {})
        data_labels = manifest.get("animation_labels") or {}
    except (OSError, ValueError, AttributeError):
        mapping = {}
        data_labels = {}
    if not isinstance(mapping, dict):
        mapping = {}
    for row in rows:
        name = mapping.get(row["key"])
        safe = isinstance(name, str) and Path(name).name == name and name.lower().endswith(".webm")
        row["animation"] = name if safe else None
        row["animation_status"] = ("available" if (root / name).is_file() else "missing") if safe else ("invalid" if name else "none")
        row["playback_mode"] = "Animated" if row["animation_status"] == "available" else "Static"
        row["animation_label"] = (data_labels.get(row["key"], name) if safe else None)
        row["validation"] = ("Upload validated" if row["key"] in data_labels else "Existing asset available") if safe and (root / name).is_file() else ("Unavailable" if name else "No animation")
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
    labels = dict(data.get("animation_labels") or {})
    staged = []
    for state, item in changes.items():
        if item is None:
            animations.pop(state, None)
            labels.pop(state, None)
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
            labels[state] = Path(item["filename"]).name
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            temporary.unlink(missing_ok=True)
            for source, _ in staged:
                source.unlink(missing_ok=True)
            raise ValueError(str(exc)) from exc
    try:
        for source, target in staged:
            os.replace(source, target)
        data["animations"] = animations
        data["animation_labels"] = labels
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as handle:
            temporary_manifest = Path(handle.name)
            json.dump(data, handle, indent=2)
            handle.write("\n")
        os.replace(temporary_manifest, manifest)
    finally:
        for source, _ in staged:
            source.unlink(missing_ok=True)
