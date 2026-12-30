"""Journalled, non-overwriting filing. Archive writes require explicit opt-in."""
from pathlib import Path
from contextlib import contextmanager
import os
import shutil
import uuid
import hashlib
import time

from .catalogue import digest, dump, stamp
from .filing_policy import proposal, validate_filename
from .diagnostics import event as diagnostic


@contextmanager
def filing_lock(catalogue):
    # Share the lock across processes and API/CLI callers.
    from .jobs import WorkerLock
    try:
        lock = WorkerLock(catalogue.data / 'filing.lock')
    except OSError as exc:
        raise ValueError('Another filing operation is active. Retry later.') from exc
    try:
        yield
    finally:
        lock.close()


def remove_verified(path, expected):
    """On Windows, verify and delete through one handle that denies writers."""
    if os.name != 'nt':
        if digest(path) != expected: raise ValueError('Inbox source changed; leaving it untouched.')
        path.unlink()
        return
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,
                       wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    handle = create(str(path),0x80000000 | 0x10000,1,None,3,0x80,None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle,os.O_RDONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise
    with os.fdopen(fd,'rb') as source:
        h = hashlib.sha256()
        for chunk in iter(lambda:source.read(1024*1024),b''): h.update(chunk)
        if h.hexdigest()!=expected: raise ValueError('Inbox source changed; leaving it untouched.')
        class Disposition(ctypes.Structure):
            _fields_ = [('DeleteFile',ctypes.c_ubyte)]
        set_info = kernel.SetFileInformationByHandle
        set_info.argtypes = [wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
        set_info.restype = wintypes.BOOL
        info = Disposition(1)
        if not set_info(handle,4,ctypes.byref(info),ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())


def plan_asset(catalogue, ident, preview=False, item_override=None, reserved=()):
    started = time.perf_counter()
    item = item_override if item_override is not None else catalogue.get(ident)
    if item['root'] != 'inbox': raise ValueError('Only inbox assets may be filed.')
    if preview and item['status'] in ('needs_review','analysed') and item.get('suggestion'):
        from .filing_policy import inferred_type
        s = item['suggestion']
        item['category'] = s.get('category','')
        item['details'] = dict(item.get('details') or {}, asset_type=inferred_type(item))
    diagnostic('plan-catalogue', elapsed_ms=round((time.perf_counter()-started)*1000, 2))
    plan = proposal(catalogue, item, item.get('details'))
    diagnostic('plan-proposal', elapsed_ms=round((time.perf_counter()-started)*1000, 2))
    with catalogue.connect() as db:
        matches = db.execute("SELECT path FROM assets WHERE root='archive' AND sha256=? ORDER BY path_key",
                             (item['sha256'],)).fetchall() if item['sha256'] else []
    for match in matches:
        path = catalogue.path('archive', match['path'])
        if match['path'] in reserved: continue
        try: validate_filename(path.name)
        except ValueError: continue  # Leave legacy archive names untouched.
        if path.is_file() and digest(path) == item['sha256']:
            diagnostic('plan-verified-duplicate', elapsed_ms=round((time.perf_counter()-started)*1000, 2))
            return dict(plan, relative=match['path'], filename=path.name, duplicate=True)
    relative = plan['relative']
    p = Path(relative)
    for number in range(1, 10000):
        candidate = relative if number == 1 else (p.parent / (p.stem + '-' + str(number) + p.suffix)).as_posix()
        validate_filename(Path(candidate).name)
        if candidate in reserved: continue
        dest = catalogue.path('archive', candidate)
        if not dest.exists() or digest(dest) == item['sha256']:
            diagnostic('plan-destination', elapsed_ms=round((time.perf_counter()-started)*1000, 2))
            return dict(plan, relative=candidate, filename=dest.name, duplicate=dest.exists(), collision_renamed=candidate!=relative)
    raise ValueError('Too many filename collisions.')


def initialise(catalogue):
    with catalogue.connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS operations(
          id TEXT PRIMARY KEY, asset_id TEXT NOT NULL, destination TEXT NOT NULL,
          sha256 TEXT NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL)''')
        db.execute('CREATE INDEX IF NOT EXISTS operations_asset ON operations(asset_id,updated)')


def publish_verified(source, destination, stage, expected_hash, checkpoint):
    """Publish a journal-owned stage without replacing an existing file."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if digest(destination) != expected_hash:
            raise ValueError('Destination exists with different content.')
    else:
        if stage.exists() and digest(stage) != expected_hash:
            stage.unlink()  # Only the journal-owned, uniquely named partial.
        if not stage.exists():
            with source.open('rb') as src, stage.open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
        if digest(stage) != expected_hash:
            raise OSError('Staged copy failed verification.')
        checkpoint('verified_stage')
        if os.name == 'nt':
            os.rename(stage, destination)
        else:
            os.link(stage, destination)
            stage.unlink()
    if digest(destination) != expected_hash:
        raise OSError('Published copy failed verification.')
    checkpoint('verified_destination')


def file_asset(catalogue, ident, allow_writes=False, expected=None, allow_cleanup=True):
    if not allow_writes:
        raise ValueError('Archive writes are disabled in this configuration.')
    if not allow_cleanup:
        raise ValueError('Filing requires verified Inbox cleanup to be enabled.')
    with filing_lock(catalogue):
        item = catalogue.get(ident)
        if item['root']=='inbox' and not catalogue.path('inbox',item['path']).exists():
            with catalogue.connect() as db:
                op = db.execute("SELECT * FROM operations WHERE asset_id=? AND state IN ('indexed','retained','cleaned') ORDER BY updated DESC LIMIT 1", (ident,)).fetchone()
            if not op or (expected is not None and expected != op['destination']):
                raise ValueError('Missing source has no matching verified filing operation.')
            _cleanup_inbox(catalogue, ident)
            target = next(x['id'] for x in item['filing_links'] if x['relation']=='filed_as' and x['path'].casefold()==op['destination'].casefold())
            return {'operation':op['id'],'archive_asset':target,'source_retained':False}
        if item['root']=='inbox' and item['status']=='source_removed':
            if catalogue.path('inbox',item['path']).exists():
                raise ValueError('A source reappeared after filing. Inspect it without removing it.')
            with catalogue.connect() as db:
                op = db.execute("SELECT * FROM operations WHERE asset_id=? AND state='cleaned' ORDER BY updated DESC LIMIT 1", (ident,)).fetchone()
            if not op or (expected is not None and expected != op['destination']):
                raise ValueError('Completed filing does not match the approved destination.')
            _cleanup_inbox(catalogue, ident)
            target = next(x['id'] for x in item['filing_links'] if x['relation']=='filed_as' and x['path'].casefold()==op['destination'].casefold())
            return {'operation':op['id'],'archive_asset':target,'source_retained':False}
        result = _file_asset(catalogue, ident, expected)
        _cleanup_inbox(catalogue, ident)
        with catalogue.connect() as db:
            db.execute("UPDATE exceptions SET resolved=1 WHERE asset_id=? AND reason LIKE 'Filing requires attention:%'", (ident,))
        result['source_retained'] = False
        return result


def _file_asset(catalogue, ident, expected=None):
    item = catalogue.get(ident)
    if item['root'] != 'inbox' or item['status'] != 'reviewed':
        raise ValueError('Only reviewed inbox images may be filed.')
    if catalogue.roots['inbox'].resolve() == catalogue.roots['archive'].resolve():
        raise ValueError('Inbox and archive must be separate.')
    source = catalogue.content(ident)
    catalogue.inspect_provenance(ident)
    item = catalogue.get(ident)
    initialise(catalogue)
    with catalogue.connect() as db:
        previous = db.execute('SELECT * FROM operations WHERE asset_id=? ORDER BY updated DESC LIMIT 1',
                              (ident,)).fetchone()
    relative = previous['destination'] if previous else plan_asset(catalogue, ident)['relative']
    validate_filename(Path(relative).name)
    if expected is not None and relative != expected:
        raise ValueError('Destination changed since approval. Prepare and approve the destination again.')
    destination = catalogue.path('archive', relative)
    if previous and (previous['state'] in ('indexed','retained') or item['filing_links']) and not destination.is_file():
        raise ValueError('Previously verified archive copy is missing. Source retained.')
    if previous:
        operation, stage = previous['id'], catalogue.path('archive', previous['stage'])
        if previous['sha256'] != item['sha256']:
            raise ValueError('Source differs from the recorded filing operation.')
    else:
        operation = str(uuid.uuid4())
        stage_relative = relative + '.' + operation + '.partial'
        stage = catalogue.path('archive', stage_relative)
        with catalogue.connect() as db:
            db.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?)',
                       (operation, ident, relative, item['sha256'], stage_relative, 'planned', stamp()))
    def checkpoint(state):
        with catalogue.connect() as db:
            db.execute('UPDATE operations SET state=?,updated=? WHERE id=?', (state, stamp(), operation))
            catalogue.event(db, 'filing_' + state, ident, {'operation': operation, 'destination': relative})
    publish_verified(source, destination, stage, item['sha256'], checkpoint)
    indexed = catalogue.index('archive', relative)
    if catalogue.get(indexed)['sha256'] != item['sha256']:
        raise OSError('Destination index verification failed.')
    catalogue.link_filed(ident, indexed)
    linked = catalogue.get(ident)['filing_links']
    if not any(x['id']==indexed and x['relation']=='filed_as' for x in linked):
        raise OSError('Filing catalogue link could not be verified.')
    checkpoint('indexed')
    return {'operation': operation, 'archive_asset': indexed, 'source_retained': True}


def cleanup_inbox(catalogue, ident, allow_cleanup=False):
    """Remove only a verified inbox copy after retaining a verified recovery copy."""
    if not allow_cleanup:
        raise ValueError('Inbox cleanup is disabled.')
    with filing_lock(catalogue):
        return _cleanup_inbox(catalogue, ident)


def _cleanup_inbox(catalogue, ident):
    initialise(catalogue)
    item = catalogue.get(ident)
    if item['root'] != 'inbox': raise ValueError('Only inbox copies can be cleaned up.')
    with catalogue.connect() as db:
        op = db.execute("SELECT * FROM operations WHERE asset_id=? AND state IN ('indexed','retained','cleaned') ORDER BY updated DESC LIMIT 1", (ident,)).fetchone()
        if not op: raise ValueError('No verified filing operation exists.')
        indexed = db.execute("SELECT sha256 FROM assets WHERE root='archive' AND path_key=?",
                             (op['destination'].casefold(),)).fetchone()
    if not indexed or indexed[0] != op['sha256'] or item['sha256'] != op['sha256']:
        raise ValueError('Destination index does not match the source.')
    if not any(x['root']=='archive' and x['relation']=='filed_as' and x['path'].casefold()==op['destination'].casefold()
               for x in item['filing_links']):
        raise ValueError('The corresponding archive catalogue link is missing.')
    dest = catalogue.path('archive', op['destination'])
    if digest(dest) != op['sha256']: raise ValueError('Destination failed verification.')
    source = catalogue.path('inbox', item['path'])
    if source.exists() and source.samefile(dest):
        raise ValueError('Inbox and archive refer to the same file.')
    retention = catalogue.data / 'retained-inbox'; retention.mkdir(exist_ok=True)
    saved = retention / (op['id'] + '.original')
    if not saved.exists():
        if not source.exists() or digest(source) != op['sha256']:
            raise ValueError('Inbox source failed verification.')
        partial = retention / (op['id'] + '.partial')
        if partial.exists() and digest(partial) != op['sha256']: partial.unlink()
        if not partial.exists():
            with source.open('rb') as src, partial.open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
        if digest(partial) != op['sha256']: raise ValueError('Recovery staging failed verification.')
        os.rename(partial, saved)
    if digest(saved) != op['sha256']: raise ValueError('Recovery copy failed verification.')
    with catalogue.connect() as db:
        db.execute("UPDATE operations SET state='retained',updated=? WHERE id=?", (stamp(), op['id']))
    if source.exists():
        remove_verified(source,op['sha256'])
    if source.exists(): raise OSError('Inbox source removal could not be verified.')
    with catalogue.connect() as db:
        db.execute("UPDATE operations SET state='cleaned',updated=? WHERE id=?", (stamp(), op['id']))
        db.execute("UPDATE assets SET status='source_removed' WHERE id=?", (ident,))
        catalogue.event(db, 'inbox_cleaned', ident, {'operation':op['id'], 'recovery_copy':str(saved)})
    return saved
