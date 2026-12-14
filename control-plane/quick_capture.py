"""Write a user-authored Quick Capture note into the active Vault Inbox."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path


PURPOSE_TAGS = ("knowledge", "task", "scheduler", "calendar", "monitoring")
MAX_TITLE_LENGTH = 240
MAX_CONTENT_LENGTH = 100_000
MAX_SOURCE_URL_LENGTH = 2_048
MAX_TAG_LENGTH = 80
BANGKOK_TZ = timezone(timedelta(hours=7), "Asia/Bangkok")


def _yaml_quote(value: str) -> str:
    # JSON strings are valid YAML quoted scalars and preserve Unicode and links.
    return json.dumps(value, ensure_ascii=False)


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii").casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
    return (slug or "quick-capture")[:72].strip("-") or "quick-capture"


def _tags(values: object) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError("Tags must be supplied as a list.")
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        if not isinstance(item, str):
            raise ValueError("Each tag must be text.")
        tag = item.strip().lstrip("#").strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LENGTH:
            raise ValueError(f"Tags must be {MAX_TAG_LENGTH} characters or fewer.")
        folded = tag.casefold()
        if folded not in seen:
            result.append(tag)
            seen.add(folded)
    return result


def render_note(payload: dict[str, object], now: datetime | None = None) -> tuple[str, str, str]:
    """Return collision-safe filename, Markdown bytes as text, and timestamp."""
    if not isinstance(payload, dict):
        raise ValueError("The capture request must be an object.")
    title = payload.get("title", "")
    content = payload.get("content", "")
    source_url = payload.get("source_url", "")
    if not isinstance(title, str) or len(title.strip()) > MAX_TITLE_LENGTH:
        raise ValueError(f"Title must be text of at most {MAX_TITLE_LENGTH} characters.")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Enter a note before saving.")
    if len(content) > MAX_CONTENT_LENGTH:
        raise ValueError(f"Notes must be {MAX_CONTENT_LENGTH} characters or fewer.")
    if not isinstance(source_url, str) or len(source_url.strip()) > MAX_SOURCE_URL_LENGTH:
        raise ValueError("Source URL is too long.")
    source_url = source_url.strip()
    if source_url and not re.match(r"^https?://[^\s]+$", source_url, re.IGNORECASE):
        raise ValueError("Source URL must begin with http:// or https://.")

    purpose_tags = _tags(payload.get("purpose_tags", []))
    invalid_purposes = [tag for tag in purpose_tags if tag not in PURPOSE_TAGS]
    if invalid_purposes:
        raise ValueError("Unknown purpose tag: " + ", ".join(invalid_purposes))
    subject_tags = _tags(payload.get("subject_tags", []))
    all_tags = _tags([*purpose_tags, *subject_tags])

    captured_at = (now or datetime.now(BANGKOK_TZ)).astimezone(BANGKOK_TZ)
    timestamp = captured_at.isoformat(timespec="seconds")
    title_value = title.strip()
    metadata = ["---", "type: quick-capture", f"created_at: {_yaml_quote(timestamp)}"]
    if title_value:
        metadata.append(f"title: {_yaml_quote(title_value)}")
    if source_url:
        metadata.append(f"source_url: {_yaml_quote(source_url)}")
    metadata.append("purpose_tags:")
    metadata.extend(f"  - {_yaml_quote(tag)}" for tag in purpose_tags)
    metadata.append("tags:")
    metadata.extend(f"  - {_yaml_quote(tag)}" for tag in all_tags)
    metadata.extend(["---", ""])
    note = "\n".join(metadata) + content
    base = _slug(title_value or content.strip().splitlines()[0].lstrip("# "))
    filename = f"{timestamp[:10]}-{base}-{captured_at.strftime('%H%M%S')}.md"
    return filename, note, timestamp


def save_to_inbox(vault_root: Path, payload: dict[str, object], now: datetime | None = None) -> dict[str, str]:
    """Create a note exclusively; add a numeric suffix if the timestamp collides."""
    inbox = vault_root / "Inbox"
    if not inbox.is_dir():
        raise OSError("The active Knowledge Vault Inbox is unavailable.")
    filename, note, timestamp = render_note(payload, now=now)
    path = inbox / filename
    stem = path.stem
    suffix = 1
    while True:
        try:
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(note)
                handle.flush()
            break
        except FileExistsError:
            path = inbox / f"{stem}-{suffix}.md"
            suffix += 1
        except OSError:
            try:
                if path.exists() and path.stat().st_size == 0:
                    path.unlink()
            except OSError:
                pass
            raise
    return {"inbox_path": path.relative_to(vault_root).as_posix(), "title": str(payload.get("title", "")).strip(),
            "created_at": timestamp}
