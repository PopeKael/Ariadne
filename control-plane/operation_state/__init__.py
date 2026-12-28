"""Library-independent operation snapshots for UI and host presentation."""
from contextlib import contextmanager
from contextvars import ContextVar
import threading
import time
import uuid

ACTIVE = frozenset(('working', 'waiting', 'queued'))
TERMINAL = frozenset(('success', 'warning', 'error', 'cancelled'))
_reporter = ContextVar('operation_reporter', default=None)


class OperationRegistry:
    def __init__(self):
        self._lock = threading.RLock()
        self._items = {}
        self._sequence = 0

    def publish(self, ident, source, title, state, stage, done=None, total=None, message='', guard=False):
        if state not in ACTIVE | TERMINAL:
            raise ValueError('Unknown operation state')
        now = time.time()
        with self._lock:
            old = self._items.get(ident, {})
            if guard and old.get('state') in TERMINAL and state in ('working', 'waiting'):
                return dict(old)
            if state in TERMINAL and done is None:
                done, total = old.get('done'), old.get('total')
            self._sequence += 1
            started = now if old.get('state') in TERMINAL and state in ACTIVE else old.get('started', now)
            item = dict(id=ident, source=source, title=title, state=state, stage=stage,
                        done=done, total=total, message=str(message)[:1000],
                        started=started, updated=now, sequence=self._sequence)
            if old.get('state') == state and old.get('finished'):
                item['finished'] = old['finished']
            elif state in TERMINAL:
                item['finished'] = now
            self._items[ident] = item
            if len(self._items) > 250:
                expired = sorted((v for v in self._items.values() if v['state'] in TERMINAL),
                                 key=lambda v: v['updated'])
                for entry in expired[:len(self._items)-250]:
                    self._items.pop(entry['id'], None)
            return dict(item)

    def snapshot(self, source=None):
        with self._lock:
            return [dict(v) for v in sorted(self._items.values(), key=lambda v: -v['sequence'])
                    if source is None or v['source'] == source]

    def forget(self, ident):
        with self._lock:
            self._items.pop(ident, None)


registry = OperationRegistry()


@contextmanager
def reporting(callback):
    token = _reporter.set(callback)
    try:
        yield
    finally:
        _reporter.reset(token)


def report(state, stage, message=''):
    callback = _reporter.get()
    if callback:
        callback(state, stage, message)


@contextmanager
def operation(source, title, stage):
    ident = source + ':' + str(uuid.uuid4())
    registry.publish(ident, source, title, 'working', stage)
    try:
        yield
    except Exception as exc:
        registry.publish(ident, source, title, 'error', stage, message=str(exc))
        raise
    else:
        registry.publish(ident, source, title, 'success', 'Complete')


class BatchActivity:
    """Coalesce concurrent thumbnail requests into one visible operation."""
    def __init__(self, source, title, stage):
        self.source, self.title, self.stage = source, title, stage
        self.ident = source + ':thumbnails'
        self.lock = threading.RLock()
        self.active = self.done = self.failed = 0
        self.timer = None

    @contextmanager
    def work(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            if not self.active and self.timer is None:
                self.done = self.failed = 0
            self.active += 1
            self._publish('working')
        failed = False
        try:
            yield
        except Exception:
            failed = True
            raise
        finally:
            with self.lock:
                self.active -= 1
                self.done += 1
                self.failed += int(failed)
                self._publish('working')
                if not self.active:
                    self.timer = threading.Timer(2, self._finish)
                    self.timer.daemon = True
                    self.timer.start()

    def _publish(self, state):
        registry.publish(self.ident, self.source, self.title, state, self.stage,
                         self.done, self.done + self.active,
                         f'{self.failed} failed' if self.failed else '')

    def _finish(self):
        with self.lock:
            if self.active:
                return
            self._publish('warning' if self.failed else 'success')
            self.timer = None
            self.done = self.failed = 0
