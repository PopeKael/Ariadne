"""Local calendar windows and source dates for read-only Vault retrieval."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import re

_ISO = r"\d{4}-\d{2}-\d{2}"
_MONTH_DATE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b", re.I)


def resolve_window(query: str, now: datetime | None = None) -> dict | None:
    """Resolve calendar expressions in the server's local timezone.

    Weeks start Monday. Rolling days include today. End dates are inclusive.
    """
    now = now or datetime.now().astimezone()
    today = now.date()
    start = end = None
    expression = None
    dates = list(re.finditer(rf"\b{_ISO}\b", query))
    try:
        if len(dates) >= 2:
            start, end = (date.fromisoformat(m.group()) for m in dates[:2])
            expression = query[dates[0].start():dates[1].end()]
        elif len(dates) == 1:
            start = end = date.fromisoformat(dates[0].group())
            expression = dates[0].group()
        elif named := list(_MONTH_DATE.finditer(query)):
            year_match = re.search(r"\b\d{4}\b", " ".join(m.group() for m in named))
            year = int(year_match.group()) if year_match else today.year
            def parse_named(value: str) -> date:
                value = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", value, flags=re.I).replace(",", "")
                parts = value.split()
                if len(parts) == 2:
                    parts.append(str(year))
                return datetime.strptime(" ".join(parts), "%B %d %Y").date()
            start = parse_named(named[0].group())
            end = parse_named(named[1].group()) if len(named) > 1 else start
            expression = query[named[0].start():named[min(len(named) - 1, 1)].end()]
        else:
            match = re.search(r"\b(yesterday|today|last week|this week|(?:the )?(?:past|last) (?:seven|7) days)\b", query, re.I)
            if not match:
                return None
            expression = match.group()
            folded = expression.casefold()
            if folded == "yesterday":
                start = end = today - timedelta(days=1)
            elif folded == "today":
                start = end = today
            elif folded in {"last week", "this week"}:
                monday = today - timedelta(days=today.weekday())
                start = monday - timedelta(days=7) if folded == "last week" else monday
                end = monday - timedelta(days=1) if folded == "last week" else today
            else:
                start, end = today - timedelta(days=6), today
        if start > end:
            return None
    except ValueError:
        return None
    return {"start": start.isoformat(), "end": end.isoformat(),
            "timezone": str(now.tzinfo), "expression": expression,
            "reference_date": today.isoformat()}


def source_date(record: dict) -> tuple[date | None, str | None]:
    """Use source chronology only. Indexing and filesystem times are not events."""
    chronology = record.get("chronology")
    if not isinstance(chronology, dict):
        metadata = record.get("retrieval_metadata")
        chronology = metadata.get("chronology", {}) if isinstance(metadata, dict) else {}
    for field in ("source_date", "published_or_occurred", "created_or_captured"):
        entry = chronology.get(field) if isinstance(chronology, dict) else None
        if isinstance(entry, dict):
            try:
                return date.fromisoformat(str(entry.get("value", ""))[:10]), str(entry.get("provenance") or field)
            except ValueError:
                pass
    for field in ("publication_date", "published_at", "created_at"):
        if record.get(field):
            try:
                return date.fromisoformat(str(record[field])[:10]), field
            except ValueError:
                pass
    return None, None


def strip_window(query: str, window: dict) -> str:
    query = re.sub(re.escape(window["expression"]), " ", query, count=1, flags=re.I)
    return re.sub(r"\s+", " ", query).strip(" ,?.")
