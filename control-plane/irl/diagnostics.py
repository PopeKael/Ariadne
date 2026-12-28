"""Bounded local request diagnostics. Never record paths, IDs or image data."""
import json
import os
from pathlib import Path
import threading
import time

_lock = threading.Lock()


def event(phase, **fields):
    try:
        base = (Path(os.environ.get('USERPROFILE', str(Path.home()))) / 'AppData/Local/Ariadne'
                if os.name == 'nt' else Path.home() / '.local/state/ariadne')
        row = json.dumps({'time': time.time(), 'phase': phase, **fields}, separators=(',', ':')) + '\n'
        with _lock:
            base.mkdir(parents=True, exist_ok=True)
            path = base / 'irl-requests.jsonl'
            if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
                path.replace(base / 'irl-requests.previous.jsonl')
            with path.open('a', encoding='utf-8') as out:
                out.write(row)
    except OSError:
        pass  # Diagnostics must never prevent browsing or filing.
