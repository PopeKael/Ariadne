"""Journalled, non-overwriting filing. Archive writes require explicit opt-in."""
from pathlib import Path
import os
import shutil
import uuid

from .catalogue import digest, dump, stamp


def initialise(catalogue):
    with catalogue.connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS operations(
          id TEXT PRIMARY KEY, asset_id TEXT NOT NULL, destination TEXT NOT NULL,
          sha256 TEXT NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL)''')


def file_asset(catalogue, ident, allow_writes=False):
    if not allow_writes:
        raise ValueError('Archive writes are disabled in this configuration.')
    item = catalogue.get(ident)
    if item['root'] != 'inbox' or item['status'] != 'reviewed':
        raise ValueError('Only reviewed inbox images may be filed.')
    source = catalogue.content(ident)
    item = catalogue.get(ident)
    # Use an explicit filename date. Unknown dates require review outside this operation.
    import re
    match = re.match(r'^(\d{4})-(\d{2})-(\d{2})(?:[-_ ]|$)', source.name)
    if not match:
        raise ValueError('A YYYY-MM-DD filename prefix is required for filing.')
    from datetime import date
    date(int(match[1]), int(match[2]), int(match[3]))
    relative = '/'.join((match[1], match[2], source.name))
    destination = catalogue.path('archive', relative)
    initialise(catalogue)
    with catalogue.connect() as db:
        previous = db.execute('SELECT * FROM operations WHERE asset_id=? AND destination=? ORDER BY updated DESC LIMIT 1',
                              (ident, relative)).fetchone()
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
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if digest(destination) != item['sha256']:
            raise ValueError('Destination exists with different content.')
    else:
        if stage.exists() and digest(stage) != item['sha256']:
            # Only the journal-owned, uniquely named partial can be replaced.
            stage.unlink()
        if not stage.exists():
            with source.open('rb') as src, stage.open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        if digest(stage) != item['sha256']:
            raise OSError('Staged copy failed verification.')
        checkpoint('verified_stage')
        if os.name == 'nt':
            os.rename(stage, destination)  # Windows refuses an existing destination.
        else:
            os.link(stage, destination)  # Atomic no-overwrite publication.
            stage.unlink()
    if digest(destination) != item['sha256']:
        raise OSError('Published copy failed verification.')
    checkpoint('verified_destination')
    indexed = catalogue.index('archive', relative)
    if catalogue.get(indexed)['sha256'] != item['sha256']:
        raise OSError('Destination index verification failed.')
    checkpoint('indexed')
    # Source is retained. Cleanup is a separate human-controlled action.
    return {'operation': operation, 'archive_asset': indexed, 'source_retained': True}


def cleanup_inbox(catalogue, ident, allow_cleanup=False):
    """Remove only a verified inbox copy after retaining a verified recovery copy."""
    if not allow_cleanup:
        raise ValueError('Inbox cleanup is disabled.')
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
    dest = catalogue.path('archive', op['destination'])
    if digest(dest) != op['sha256']: raise ValueError('Destination failed verification.')
    source = catalogue.path('inbox', item['path'])
    retention = catalogue.data / 'retained-inbox'; retention.mkdir(exist_ok=True)
    saved = retention / (op['id'] + '.original')
    if not saved.exists():
        if not source.exists() or digest(source) != op['sha256']:
            raise ValueError('Inbox source failed verification.')
        partial = retention / (op['id'] + '.partial')
        if partial.exists() and digest(partial) != op['sha256']: partial.unlink()
        if not partial.exists():
            with source.open('rb') as src, partial.open('xb') as dst: shutil.copyfileobj(src, dst, 1024 * 1024)
        if digest(partial) != op['sha256']: raise ValueError('Recovery staging failed verification.')
        os.rename(partial, saved)
    if digest(saved) != op['sha256']: raise ValueError('Recovery copy failed verification.')
    with catalogue.connect() as db:
        db.execute("UPDATE operations SET state='retained',updated=? WHERE id=?", (stamp(), op['id']))
    if source.exists():
        if digest(source) != op['sha256']: raise ValueError('Inbox source changed; leaving it untouched.')
        source.unlink()
    with catalogue.connect() as db:
        db.execute("UPDATE operations SET state='cleaned',updated=? WHERE id=?", (stamp(), op['id']))
        db.execute("UPDATE assets SET status='source_removed' WHERE id=?", (ident,))
        catalogue.event(db, 'inbox_cleaned', ident, {'operation':op['id'], 'recovery_copy':str(saved)})
    return saved
