"""Ariadne presentation adapter. Libraries publish snapshots, never avatar commands."""
import json
import threading
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

from operation_state import registry

_lock = threading.RLock()
_remote = []
_media_active = False
_revision = 0


def invalidate():
    global _revision
    with _lock:
        _revision += 1


def note_media(state):
    global _media_active
    with _lock:
        _media_active = state in ('working', 'waiting', 'loading_model', 'thinking')
        invalidate()


def media_active():
    with _lock:
        return _media_active


def preferred():
    with _lock:
        rows = registry.snapshot('irl') + list(_remote)
    active = [r for r in rows if r['state'] in ('working', 'waiting', 'queued')]
    if active:
        row = max(active, key=lambda r: (r['state'] == 'working', r['updated'], r.get('sequence', 0)))
        state = 'working' if row['state'] == 'working' else 'waiting'
    else:
        recent = [r for r in rows if time.time() - r.get('finished', 0) < 4]
        if not recent:
            return None
        row = max(recent, key=lambda r: (r['updated'], r.get('sequence', 0)))
        state = {'success':'success', 'warning':'warning', 'error':'error',
                 'cancelled':'warning'}.get(row['state'], 'warning')
    return state, (row['title'] + ' — ' + row['stage'])[:500]


def start(emit, can_present, vrl_origin):
    """Observe an already-running standalone VRL without launching or owning it."""
    global _remote
    origin = urlsplit(vrl_origin)
    remote_url = (vrl_origin + '/api/v1/operations' if origin.scheme == 'http'
                  and origin.hostname in ('localhost', '127.0.0.1')
                  and not origin.path and not origin.query and not origin.fragment else None)

    def watch():
        global _remote
        previous = None
        previous_revision = -1
        while True:
            if remote_url:
                try:
                    with urlopen(remote_url, timeout=.5) as response:
                        data = json.load(response)
                    remote = data if isinstance(data, list) else []
                except (OSError, ValueError):
                    remote = []
                with _lock:
                    _remote = remote
            selection = preferred()
            if can_present():
                with _lock:
                    revision = _revision
                if selection != previous or (selection and revision != previous_revision):
                    try:
                        delivered = emit(*(selection or ('idle', None)))
                        if delivered is not False:
                            previous = selection
                            previous_revision = revision
                    except Exception:
                        pass  # Presentation must never stop the operation monitor.
            else:
                previous = None
            time.sleep(1)

    threading.Thread(target=watch, name='library-activity', daemon=True).start()
