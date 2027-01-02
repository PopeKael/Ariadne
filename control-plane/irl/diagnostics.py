"""Bounded local request diagnostics. Never record paths, IDs or image data."""
import json
import os
from pathlib import Path
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
import uuid

_lock = threading.Lock()
_request_id = ContextVar('irl_request_id', default=None)


@contextmanager
def request_trace():
    token = _request_id.set(uuid.uuid4().hex[:12])
    try:
        yield
    finally:
        _request_id.reset(token)


@contextmanager
def stage(name, threshold_ms=0):
    """Record elapsed startup stages without paths, queries or image data."""
    started = time.perf_counter()
    cpu_started = time.thread_time()
    try:
        yield
    finally:
        elapsed = (time.perf_counter()-started)*1000
        if elapsed >= threshold_ms:
            event('stage', stage=name, elapsed_ms=round(elapsed, 2),
                  thread_cpu_ms=round((time.thread_time()-cpu_started)*1000, 2))


def event(phase, **fields):
    try:
        override = os.environ.get('ARIADNE_IRL_DIAGNOSTICS')
        if override:
            base = Path(override)
        elif os.name == 'nt':
            base = Path(os.environ.get('USERPROFILE', str(Path.home()))) / 'AppData/Local/Ariadne'
        else:
            base = Path.home() / '.local/state/ariadne'
        ident = _request_id.get()
        row = json.dumps({'time': time.time(), 'phase': phase,
                          **({'request_id': ident} if ident else {}), **fields}, separators=(',', ':')) + '\n'
        with _lock:
            base.mkdir(parents=True, exist_ok=True)
            path = base / 'irl-requests.jsonl'
            if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
                path.replace(base / 'irl-requests.previous.jsonl')
            with path.open('a', encoding='utf-8') as out:
                out.write(row)
    except OSError:
        pass  # Diagnostics must never prevent browsing or filing.
