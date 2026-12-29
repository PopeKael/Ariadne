"""Short HTTP requests for potentially slow, read-only filing previews."""
import logging
import threading
import time
import uuid
from operation_state import registry

from . import batches

_lock = threading.Lock()
_runs = {}
_ttl = 900
_max_active = 2


def start(cat, batch):
    # Validate membership before admitting work. No approval or filing occurs here.
    _, ids, deferred = batches.members(cat, batch)
    with _lock:
        now = time.monotonic()
        for key in list(_runs):
            run = _runs[key]
            if run['state'] != 'running' and now - run['updated'] > _ttl:
                del _runs[key]
        finished = sorted((r['updated'], key) for key, r in _runs.items() if r['state'] != 'running')
        for _, key in finished[:-7]:
            del _runs[key]
        for key, run in _runs.items():
            if run['batch'] == batch and run['state'] == 'running':
                return {'id': key}
        if sum(r['state'] == 'running' for r in _runs.values()) >= _max_active:
            raise ValueError('Other filing previews are running. Retry shortly.')
        ident = str(uuid.uuid4())
        _runs[ident] = dict(batch=batch, state='running', phase='metadata', done=0,
                            total=len(ids), updated=now)
    activity = 'irl:preview:' + ident
    registry.publish(activity, 'irl', 'Filing preparation', 'working', 'Reading saved metadata', 0, len(ids))

    def progress(phase, done, total):
        with _lock:
            _runs[ident].update(phase=phase, done=done, total=total, updated=time.monotonic())
        registry.publish(activity, 'irl', 'Filing preparation', 'working',
                         'Reading saved metadata' if phase=='metadata' else 'Validating destinations', done, total)

    def work():
        try:
            row, current_ids, current_deferred = batches.members(cat, batch)
            items = []
            for n, asset in enumerate(current_ids, 1):
                items.append(dict(batches.describe(cat, asset), deferred=asset in current_deferred))
                progress('metadata', n, len(current_ids))
            data = dict(id=batch, created=row['created'], items=items)
            prepared = batches.prepare(cat, batch, entries={i['id']: i for i in items}, progress=progress)
            with _lock:
                _runs[ident].update(state='completed', data=data, prepared=prepared, updated=time.monotonic())
            registry.publish(activity, 'irl', 'Filing preparation', 'success', 'Preparation complete', len(current_ids), len(current_ids))
        except Exception:
            logging.exception('IRL filing preview failed')
            registry.publish(activity, 'irl', 'Filing preparation', 'error', 'Preparation failed')
            with _lock:
                _runs[ident].update(state='failed', error='Filing preview failed. Retry or check Ariadne logs.',
                                    updated=time.monotonic())

    threading.Thread(target=work, name='irl-filing-preview', daemon=True).start()
    return {'id': ident}


def status(batch, ident):
    with _lock:
        run = _runs.get(ident)
        if run and run['state'] != 'running' and time.monotonic() - run['updated'] > _ttl:
            del _runs[ident]
            run = None
        if not run or run['batch'] != batch:
            raise KeyError('Filing preview expired or the service restarted. Retry preparation.')
        return {key: value for key, value in run.items() if key not in ('batch', 'updated')}
