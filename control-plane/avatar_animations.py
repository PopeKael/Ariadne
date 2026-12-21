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


def animation_slots(manifest, state):
    variants = manifest.get("animation_variants", {})
    labels = manifest.get("animation_variant_labels", {})
    if isinstance(variants, dict) and state in variants:
        files = variants[state]
        names = labels.get(state, []) if isinstance(labels, dict) else []
    else:
        legacy = manifest.get("animations") or {}
        legacy_labels = manifest.get("animation_labels") or {}
        files = [legacy.get(state) if isinstance(legacy, dict) else None]
        names = [legacy_labels.get(state) if isinstance(legacy_labels, dict) else None]
    files = files if isinstance(files, list) else []
    names = names if isinstance(names, list) else []
    return [(files[i] if i < len(files) else None,
             names[i] if i < len(names) else None) for i in range(3)]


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
        if not isinstance(manifest, dict):
            manifest = {}
    except (OSError, ValueError, AttributeError):
        manifest = {}
    for row in rows:
        slots = []
        for name, label in animation_slots(manifest, row["key"]):
            safe = isinstance(name, str) and Path(name).name == name and name.lower().endswith(".webm")
            status = ("available" if (root / name).is_file() else "missing") if safe else ("invalid" if name else "none")
            slots.append({"filename": name if safe else None, "label": label or name if safe else None,
                          "status": status, "validation": ("Upload validated" if label else "Existing asset available") if status == "available" else ("Unavailable" if name else "No animation")})
        row["animation_slots"] = slots
        first = next((slot for slot in slots if slot["filename"]), slots[0])
        name = first["filename"]
        row["animation"] = name
        row["animation_status"] = first["status"]
        row["playback_mode"] = "Animated" if row["animation_status"] == "available" else "Static"
        row["animation_label"] = first["label"]
        row["validation"] = first["validation"]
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
    variants = dict(data.get("animation_variants") or {})
    variant_labels = dict(data.get("animation_variant_labels") or {})
    slots = {}
    jobs = []
    for state, change in changes.items():
        previous = animation_slots(data, state)
        requested = change if isinstance(change, list) else [change]
        if len(requested) > 3:
            raise ValueError("A state supports at most three animations.")
        requested = requested + [None] * (3 - len(requested))
        slots[state] = [None] * 3
        for index, item in enumerate(requested):
            if item is None:
                continue
            if isinstance(item, dict) and "saved" in item:
                match = next(((name, label) for name, label in previous if name == item["saved"] and name), None)
                if not match:
                    raise ValueError("Saved animation does not belong to this state.")
                slots[state][index] = match
            else:
                jobs.append((state, index, item))
    with tempfile.TemporaryDirectory(dir=root) as staging_dir:
        staged = []
        for state, index, item in jobs:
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
            with tempfile.NamedTemporaryFile(dir=staging_dir, suffix=".webm", delete=False) as handle:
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
                slots[state][index] = (name, Path(item["filename"]).name)
            except (subprocess.SubprocessError, OSError, ValueError) as exc:
                temporary.unlink(missing_ok=True)
                for source, _ in staged:
                    source.unlink(missing_ok=True)
                raise ValueError(str(exc)) from exc
        try:
            for state, entries in slots.items():
                names = [entry[0] for entry in entries if entry]
                if len(names) != len(set(names)):
                    raise ValueError("Choose distinct animations for each slot.")
                variants[state] = [entry[0] if entry else None for entry in entries]
                variant_labels[state] = [entry[1] if entry else None for entry in entries]
                first = next((entry for entry in entries if entry), None)
                if first:
                    animations[state], labels[state] = first[0], first[1] or first[0]
                else:
                    animations.pop(state, None)
                    labels.pop(state, None)
            for source, target in staged:
                os.replace(source, target)
            data["animations"] = animations
            data["animation_labels"] = labels
            data["animation_variants"] = variants
            data["animation_variant_labels"] = variant_labels
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=staging_dir, delete=False) as handle:
                temporary_manifest = Path(handle.name)
                json.dump(data, handle, indent=2)
                handle.write("\n")
            os.replace(temporary_manifest, manifest)
        finally:
            for source, _ in staged:
                source.unlink(missing_ok=True)
