# Homepage Quick Capture

The Ariadne Home page replaces its inline **Ask Ariadne** composer with **Quick Capture**. Chat remains available from the navigation and the card's **Open Chat** link.

Quick Capture writes a Markdown note straight to the active configured Knowledge Vault's `Inbox/` directory. It does not call a model, start ingestion, route the note, create a task, or schedule work.

## Note format

Each note has YAML front matter containing `type: quick-capture`, a Bangkok-local ISO `created_at` timestamp, and optional `title` and `source_url` fields. Selected purpose values are written under `purpose_tags`; `tags` contains both purpose and user-entered subject tags. Each list entry is quoted as a YAML string. The Markdown body is appended exactly as entered.

## Assistant recommendation format

When an assistant recommends saving information to the Knowledge Vault, it should give Warren these fields ready to paste into Quick Capture:

```text
Title: <short title>
Purpose: <one or more of knowledge, task, scheduler, calendar, monitoring>
Note:
<the complete Markdown note>
Subject Tags: <comma-separated phrases; preserve multiword phrases>
Source URL: <include when available>
```

Title and Source URL are optional when unavailable. Keep subject tags as plain comma-separated phrases; no hashtag prefix is required. Do not fabricate source URLs.

In the form, enter subject phrases separated by commas (for example, `local AI, project planning`). Quick Capture trims whitespace, keeps each multiword phrase intact, removes duplicate phrases case-insensitively, and stores tags with the selected purpose values in YAML front matter.

Filenames combine the capture date, a sanitized title (or first body line), and capture time. A file is opened exclusively; a same-name collision receives a numeric suffix and never overwrites an existing note.

The active Vault manifest recognizes scalar `title`, `source_url`, and `created_at` metadata and hashes the complete Markdown source. Normal intake moves the original Markdown bytes from Inbox to `Processed/` or `Failed/`; the purpose and subject tag lists remain in that source for later processors. This change does not extend the catalogue schema or make any service act on the tags.

## Verification

Run from `control-plane/`:

```powershell
python -m unittest test_quick_capture.py
node test_quick_capture_tags.cjs
```

The Python tests use a temporary Vault and cover file creation, body and link preservation, normal manifest metadata extraction, tag retention in the Markdown source, collision handling, and validation before filing. The JavaScript test covers comma-separated phrases, whitespace trimming, duplicate removal, and tag-length validation.

Checkpoint verification (2026-12-14, Asia/Bangkok): `python -m unittest test_quick_capture.py` passed all 4 tests; `node --check home.js`, `node test_quick_capture_tags.cjs`, and `git diff --check` passed. A static HTML/CSS structure check confirmed that the greeting precedes the single left-column scroll container and that Quick Capture and Recent Chats are inside it; height clamps were checked at 1080, 760, 600, 480, and 360 CSS pixels. Browser rendering at different zoom levels could not be verified: the local preview route was unavailable under the browser's file/network policy. Visual confirmation in the running homepage remains outstanding.

At the checkpoint, the live `/api/home/health` response reported RUN · HERA (`prod`) active and ready. DEV is configured as unavailable; its local Signal and Discovery health endpoints refused connections, as expected for that configuration. RUN Signal and Discovery health endpoints responded; Discovery was mid-refresh and showed `attention`, with the last refresh listing an ESA feed HTTP 404. This is a runtime observation unrelated to Quick Capture; recheck after the refresh completes.
