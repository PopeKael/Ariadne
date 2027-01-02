"""Operator-authorised, root-only archive processing using the IRL filing journal."""
import json
import os
import sqlite3
from pathlib import Path
import threading
import time
import uuid

from .catalogue import EXTENSIONS, digest, dump, stamp, store_details
from .filing import filing_lock, publish_verified, remove_verified
from .filing_policy import proposal as filing_proposal
from .diagnostics import stage

SAMPLE_LIMIT = 10
_cache_lock = threading.Lock()
_cache = {}


class ReviewRequired(ValueError):
    pass


def review_issues(cat, item):
    """Return the same requirements used by historical filing as field-level guidance."""
    from .semantic import quality
    approved = dict(item, status='reviewed')
    messages = {
        'Descriptive title required': ('title', 'Enter a descriptive title.'),
        'Description needs review': ('description', 'Add a description that meets the configured minimum.'),
        'Classification required': ('category', 'Choose a primary category.'),
    }
    issues = [dict(field=messages.get(issue, ('metadata', issue))[0],
                   message=messages.get(issue, ('metadata', issue))[1])
              for issue in quality(approved, cat.data)]
    primary = str(approved.get('category') or '').split('/')[0]
    if primary not in cat.taxonomy()['subjects']:
        issues = [i for i in issues if i['field'] != 'category']
        issues.append({'field':'category', 'message':'Choose an enabled primary category.'})
    return issues


def review_draft_issues(cat, ident, fields):
    item = cat.get(ident)
    draft = dict(item, **{k:fields[k] for k in ('title','description','category') if k in fields})
    draft['details'] = dict(item.get('details') or {}, **(fields.get('details') or {}))
    return review_issues(cat, draft)


def next_review(cat, after=''):
    """Find the next outstanding root image, wrapping at the end of the list."""
    with cat.connect() as db:
        base = """SELECT a.id,a.title,h.source FROM historical_items h JOIN assets a
          ON a.path_key=h.path_key AND a.root='archive'
          WHERE h.state IN ('exception','failure') AND (h.asset_id IS NULL OR h.asset_id=a.id)
          AND instr(h.source,'/')=0 AND instr(h.source,char(92))=0"""
        row = db.execute(base + " AND h.path_key>? ORDER BY h.path_key LIMIT 1",
                         (after.casefold(),)).fetchone()
        if not row and after:
            row = db.execute(base + " AND h.path_key<>? ORDER BY h.path_key LIMIT 1",
                             (after.casefold(),)).fetchone()
    return dict(row) if row else None


def recovery_for_asset(jobs, ident):
    """Find an outstanding root-image recovery, including older unlinked failures."""
    cat = jobs.catalogue
    with cat.connect() as db:
        row = db.execute("""SELECT h.source,h.state,h.error FROM assets a
          JOIN historical_items h ON h.path_key=a.path_key
          WHERE a.id=? AND a.root='archive' AND (h.asset_id IS NULL OR h.asset_id=a.id)
          AND h.state IN ('exception','failure')""", (ident,)).fetchone()
        if not row or not root_name(row['source']): return None
        active = db.execute("""SELECT state,request FROM jobs WHERE kind='historical'
          AND state IN ('queued','running','stopping','paused')""").fetchall()
    allowed = all(r['state']=='paused' and json.loads(r['request']).get('full') for r in active)
    return dict(row, available=bool(allowed and jobs.allow_writes and jobs.classifier is not None))


def recover_asset(jobs, ident, confirmed=False):
    """Submit one approved historical image through the existing verified move workflow."""
    if not confirmed: raise ValueError('Confirm historical recovery and filing.')
    recovery = recovery_for_asset(jobs, ident)
    if not recovery or not recovery['available']:
        raise ValueError('This historical recovery is unavailable. Check the historical job state.')
    item = jobs.catalogue.get(ident)
    issues = review_issues(jobs.catalogue, item)
    if item['status'] != 'reviewed' or issues:
        raise ValueError('Save valid catalogue metadata before filing. ' +
                         ' '.join(i['message'] for i in issues))
    return start(jobs, confirmed=True, recover=True, names=[recovery['source']], reviewed_only=True)


def root_name(name):
    return (isinstance(name, str) and name not in ('', '.', '..') and
            '/' not in name and '\\' not in name and ':' not in name and
            Path(name).suffix.lower() in EXTENSIONS)


def invalidate(cat):
    with _cache_lock:
        _cache.pop(str(cat.roots['archive']), None)


def forget_source(cat, name):
    # Avoid re-enumerating a large SMB directory after every successful move.
    with _cache_lock:
        entry = _cache.get(str(cat.roots['archive']))
        if entry:
            if 'reappeared' in entry:
                entry['reappeared'] = [n for n in entry['reappeared'] if n != name.casefold()]
            if 'names' in entry:
                entry['names'] = [n for n in entry['names'] if n.casefold()!=name.casefold()]
            if entry.get('refreshing') or entry.get('scanning'):
                entry.setdefault('removed', set()).add(name.casefold())


def _scan(cat):
    key = str(cat.roots['archive'])
    try:
        entries_found = []
        with stage('historical.root_discovery', 250), os.scandir(key) as entries:
            for entry in entries:
                if (root_name(entry.name) and not entry.is_symlink()
                        and entry.is_file(follow_symlinks=False)
                        and not getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0) & 0x400):
                    entries_found.append((entry.name, entry.stat(follow_symlinks=False)))
        names = [name for name, _ in entries_found]
        with _cache_lock:
            removed = _cache.get(key, {}).get('removed', set())
            _cache[key] = {'names': sorted((n for n in names if n.casefold() not in removed), key=str.casefold),
                           'at': time.monotonic(), 'inventory_pending': True}
        threading.Thread(target=_inventory_missing, args=(cat,entries_found), daemon=True).start()
    except (OSError, sqlite3.Error) as exc:
        with _cache_lock:
            previous = _cache.get(key, {})
            _cache[key] = ({'names': previous['names'], 'refresh_error': str(exc), 'at': time.monotonic()}
                           if 'names' in previous else {'error': str(exc), 'at': time.monotonic()})


def _inventory_missing(cat, entries_found):
    """Populate missing directory facts in short transactions after discovery."""
    key = str(cat.roots['archive'])
    try:
        with stage('historical.catalogue_directory_facts', 250):
            with cat.connect() as db:
                existing = {r[0] for r in db.execute(
                    "SELECT path_key FROM assets WHERE root='archive' AND instr(path,'/')=0 AND instr(path,char(92))=0")}
                claimed = {r[0].casefold() for r in db.execute("""SELECT i.item FROM job_items i
                  JOIN jobs j ON j.id=i.job_id WHERE j.kind='historical'
                  AND j.state IN ('queued','running','stopping') AND i.state IN ('pending','running')""")}
            missing = [(n,s) for n,s in entries_found if n.casefold() not in existing and n.casefold() not in claimed]
            for start in range(0, len(missing), 25):
                with cat.connect() as db:
                    cat.inventory_batch(db, 'archive', missing[start:start+25])
                if start + 25 < len(missing): time.sleep(.05)
            reappeared_names(cat)  # Prepare the gallery's cached exception set off the request path.
    except (OSError, sqlite3.Error) as exc:
        with _cache_lock:
            entry = _cache.get(key)
            if entry and 'names' in entry: entry['refresh_error'] = str(exc)
    finally:
        with _cache_lock:
            entry = _cache.get(key)
            if entry and 'names' in entry: entry['inventory_pending'] = False


def discovery(cat, refresh=False):
    """Read-only, asynchronous root enumeration. Never descends into folders."""
    if 'archive' not in cat.roots:
        return {'error': 'Archive root is not configured.'}
    key = str(cat.roots['archive'])
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None or (not entry.get('scanning') and not entry.get('refreshing') and not entry.get('inventory_pending') and
                             (refresh or time.monotonic() - entry['at'] > 120)):
            if entry and 'names' in entry:
                entry['refreshing'] = True
                entry['removed'] = set()
                threading.Thread(target=_scan, args=(cat,), daemon=True).start()
                return dict(entry)
            _cache[key] = {'scanning': True}
            threading.Thread(target=_scan, args=(cat,), daemon=True).start()
            return {'scanning': True}
        return dict(entry)


def reappeared_names(cat, cached_only=False):
    """Previously filed names actually present in the cached root inventory."""
    with _cache_lock:
        entry = _cache.get(str(cat.roots['archive']), {})
        if 'reappeared' in entry:
            return list(entry['reappeared'])
        if cached_only:
            return []
        names = {name.casefold() for name in entry.get('names', ())}
    if not names:
        return []
    with cat.connect() as db:
        found = [r[0] for r in db.execute(
            "SELECT path_key FROM historical_items WHERE state='filed'") if r[0] in names]
    with _cache_lock:
        if _cache.get(str(cat.roots['archive'])) is entry:
            entry['reappeared'] = found
    return found


def job_status(cat, db=None):
    """Read the durable job checkpoint without enumerating the archive root."""
    if db is None:
        with cat.connect() as connection:
            return job_status(cat, connection)
    current = db.execute("""SELECT id,state,created,updated,error,request FROM jobs
      WHERE kind='historical' ORDER BY CASE WHEN state IN ('running','stopping','queued','paused')
      THEN 0 ELSE 1 END,created DESC LIMIT 1""").fetchone()
    if not current:
        return None
    job = dict(current)
    request = json.loads(job.pop('request'))
    job['full'] = bool(request.get('full'))
    job['resume_ready'] = True
    job['filed'] = db.execute("SELECT count(*) FROM historical_items WHERE job_id=? AND state='filed'",
                             (job['id'],)).fetchone()[0]
    job['counts'] = dict(db.execute('SELECT state,count(*) FROM job_items WHERE job_id=? GROUP BY state', (job['id'],)))
    job['total'] = sum(job['counts'].values())
    job['elapsed_seconds'] = db.execute("""SELECT coalesce(sum(max(0,coalesce(ended,?)-started)),0)
      FROM historical_sessions WHERE job_id=?""", (time.time(),job['id'])).fetchone()[0]
    job['current'] = (db.execute("SELECT item FROM job_items WHERE job_id=? AND state='running' LIMIT 1",
                                 (job['id'],)).fetchone() or [''])[0]
    from operation_state import registry
    operation = next((r for r in registry.snapshot('irl') if r['id']=='irl:'+job['id']), {})
    job['operation'] = operation.get('stage', '')
    if not job['full']:
        job['results'] = [dict(r) for r in db.execute("""SELECT source,asset_id,state,destination,error
          FROM historical_items WHERE job_id=? ORDER BY source LIMIT ?""", (job['id'],SAMPLE_LIMIT))]
    return job


def inventory(cat, offset=0, limit=40, refresh=False):
    scan = discovery(cat, refresh)
    if scan.get('scanning') or scan.get('error'):
        return scan
    with cat.connect() as db:
        records = {r['path_key']: dict(r) for r in db.execute("""
          SELECT a.id,a.path_key,a.title,a.status,a.category,
          EXISTS(SELECT 1 FROM suggestions s WHERE s.asset_id=a.id) suggested,
          EXISTS(SELECT 1 FROM enrichments e WHERE e.asset_id=a.id) enriched
          FROM assets a WHERE a.root='archive' AND instr(a.path,'/')=0 AND instr(a.path,char(92))=0""")}
        history = {r['path_key']: dict(r) for r in db.execute('SELECT * FROM historical_items')}
        accepted = db.execute('SELECT job_id FROM historical_acceptance WHERE singleton=1').fetchone()
        counts = {'remaining': 0, 'processed': 0, 'filed': 0, 'exceptions': 0, 'failures': 0}
        for h in history.values():
            if h['state'] == 'filed': counts['filed'] += 1
            elif h['state'] == 'exception': counts['exceptions'] += 1
            elif h['state'] == 'failure': counts['failures'] += 1
        counts['processed'] = counts['filed'] + counts['exceptions'] + counts['failures']
        items = []
        for name in scan['names']:
            key = name.casefold(); h = history.get(key); a = records.get(key)
            if h and h['state'] == 'filed':
                # A new file at a previously filed name needs separate inspection.
                counts['exceptions'] += 1
                items.append({'name':name,'id':None,'title':Path(name).stem,'state':'reappeared',
                              'category':'','saved_analysis':False,
                              'error':'A file reappeared at a previously filed path. Inspect manually.'})
                continue
            state = h['state'] if h else 'pending'
            if state in ('pending', 'processing'): counts['remaining'] += 1
            items.append({'name': name, 'id': a['id'] if a else (h or {}).get('asset_id'),
                          'title': a['title'] if a else Path(name).stem, 'state': state,
                          'category': a['category'] if a else '',
                          'saved_analysis': bool(a and (a['suggested'] or a['enriched'])),
                          'error': (h or {}).get('error', '')})
        job = job_status(cat, db)
        return {'counts': counts, 'items': items[max(0, offset):max(0, offset)+min(100, max(1, limit))],
                'total': len(items), 'accepted': bool(accepted), 'job': job, 'sample_limit': SAMPLE_LIMIT,
                'inventory_pending': bool(scan.get('inventory_pending')),
                'discovery_warning': scan.get('refresh_error', ''),
                'acceptance_candidate': None, 'accepted_candidate': None}


def start(jobs, *, confirmed=False, full=False, limit=SAMPLE_LIMIT, names=None, recover=False, recover_all=False,
          reviewed_only=False):
    cat = jobs.catalogue
    if not confirmed or not jobs.allow_writes:
        raise ValueError('Explicit historical archive authorisation and archive writes are required.')
    if not jobs.ready.wait(5):
        raise ValueError('The IRL worker is not ready. Retry after startup.')
    if jobs.classifier is None:
        raise ValueError('Local inference is unavailable.')
    if not isinstance(limit, int) or not 1 <= limit <= SAMPLE_LIMIT:
        raise ValueError('Controlled subsets must contain between 1 and 10 images.')
    if reviewed_only and (not recover or full or not isinstance(names,list) or len(names)!=1 or recover_all):
        raise ValueError('Reviewed recovery requires one selected historical image.')
    if reviewed_only:
        if not root_name(names[0]) or not cat.path('archive',names[0]).is_file():
            raise ValueError('The reviewed root image is no longer available.')
        # A single reviewed asset does not need a full SMB root discovery.
        scan = {'names':names}
    else:
        scan = discovery(cat)
        if 'names' not in scan: raise ValueError('Wait for the read-only archive discovery to finish.')
        if scan.get('inventory_pending'): raise ValueError('Catalogue directory facts are still indexing in the background.')
    ident = str(uuid.uuid4())
    with cat.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        active = db.execute("SELECT state FROM jobs WHERE kind='historical' AND state IN ('queued','running','stopping','paused')").fetchall()
        if active and not (not full and (names or recover_all) and all(r['state']=='paused' for r in active)):
            raise ValueError('Resume or finish the existing historical job first.')
        if recover_all and (not recover or full or names is not None):
            raise ValueError('Bulk recovery must be explicitly requested on its own.')
        if recover and not recover_all and (full or not isinstance(names,list) or not 1 <= len(names) <= SAMPLE_LIMIT):
            raise ValueError('Recovery requires up to ten explicitly selected exceptions.')
        blocked = {r[0] for r in db.execute("SELECT path_key FROM historical_items WHERE state IN ('filed','exception','failure')"
                    if not recover else """SELECT path_key FROM historical_items h WHERE state NOT IN ('exception','failure')
                    AND NOT (state='pending' AND EXISTS(SELECT 1 FROM historical_moves m
                    WHERE m.path_key=h.path_key AND m.state<>'cleaned'))""")}
        eligible = [n for n in scan['names'] if n.casefold() not in blocked]
        if names is not None:
            if full or not isinstance(names,list) or not 1 <= len(names) <= SAMPLE_LIMIT or any(not root_name(n) for n in names):
                raise ValueError('Select up to 10 direct root images for a controlled subset.')
            selected = {n.casefold() for n in names}
            eligible = [n for n in eligible if n.casefold() in selected]
            if len(eligible)!=len(selected): raise ValueError('The selected images are no longer eligible.')
        elif not full and not recover_all: eligible = eligible[:limit]
        if not eligible: raise ValueError('No eligible root images remain.')
        if recover:
            for name in eligible:
                previous = db.execute("SELECT state,error,job_id FROM historical_items WHERE path_key=?", (name.casefold(),)).fetchone()
                interrupted = db.execute("SELECT 1 FROM historical_moves WHERE path_key=? AND state<>'cleaned'",
                                         (name.casefold(),)).fetchone()
                if not previous or not (previous['state'] in ('exception','failure') or
                                        previous['state']=='pending' and interrupted):
                    raise ValueError('Recovery requires a persisted exception or failure.')
                cat.event(db, 'historical_recovery_requested', None, {'source':name,'previous':dict(previous)})
        db.execute('INSERT INTO jobs(id,kind,state,request,created,updated) VALUES(?,?,?,?,?,?)',
                   (ident, 'historical', 'queued', dump({'root':'archive','full':bool(full),
                                                       'recovery':bool(recover),
                                                       'reviewed_only':bool(reviewed_only),
                                                       'recovery_accepted':bool(full)}), stamp(), stamp()))
        db.executemany('INSERT INTO job_items(job_id,item) VALUES(?,?)', ((ident,n) for n in eligible))
        db.executemany("""INSERT INTO historical_items(path_key,source,state,job_id,updated)
          VALUES(?,?,'pending',?,?) ON CONFLICT(path_key) DO UPDATE SET
          state=CASE WHEN ? AND historical_items.state IN ('exception','failure')
            THEN historical_items.state ELSE 'pending' END,job_id=excluded.job_id,
          error=CASE WHEN ? AND historical_items.state IN ('exception','failure')
            THEN historical_items.error ELSE '' END,updated=excluded.updated""",
          ((n.casefold(),n,ident,stamp(),recover,recover) for n in eligible))
    jobs.publish(ident, 'historical', 'archive', 'queued', 'Queued')
    jobs.wake.set()
    return {'job': ident, 'total': len(eligible)}


def action(jobs, ident, action, confirmed=False):
    cat = jobs.catalogue
    if not confirmed: raise ValueError('Explicit historical control confirmation is required.')
    with cat.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM jobs WHERE id=? AND kind='historical'", (ident,)).fetchone()
        if not row: raise ValueError('Historical job not found.')
        if action == 'stop' and row['state'] in ('stopping','paused'):
            return {'state':row['state']}
        if action == 'stop' and row['state'] in ('queued','running'):
            state = 'stopping' if row['state']=='running' else 'paused'
        elif action == 'resume' and row['state']=='paused':
            if not jobs.allow_writes or jobs.classifier is None:
                raise ValueError('Historical processing is unavailable.')
            with _cache_lock:
                if _cache.get(str(cat.roots['archive']), {}).get('inventory_pending'):
                    raise ValueError('Catalogue directory facts are still indexing in the background.')
            if db.execute("SELECT 1 FROM jobs WHERE kind='historical' AND id<>? AND state IN ('queued','running','stopping')", (ident,)).fetchone():
                raise ValueError('Another historical job is active.')
            # Older recovery jobs temporarily marked held records pending.
            # Restore their audited reasons until a verified filing resolves them.
            request = json.loads(row['request'])
            if not request.get('full') and not request.get('recovery') and db.execute(
                    'SELECT count(*) FROM job_items WHERE job_id=?', (ident,)).fetchone()[0] > SAMPLE_LIMIT:
                pending = {r[0] for r in db.execute("SELECT item FROM job_items WHERE job_id=? AND state='pending'", (ident,))}
                for event in db.execute("SELECT detail FROM events WHERE action='historical_recovery_requested' ORDER BY seq DESC"):
                    detail = json.loads(event[0]); name = detail.get('source'); previous = detail.get('previous', {})
                    if name in pending and previous.get('state') in ('exception','failure'):
                        db.execute("""UPDATE historical_items SET state=?,error=? WHERE path_key=?
                          AND job_id=? AND state='pending'""", (previous['state'],previous.get('error',''),name.casefold(),ident))
                        pending.remove(name)
            state = 'queued'
        else: raise ValueError('Historical job cannot be changed in this state.')
        db.execute('UPDATE jobs SET state=?,updated=?,error=? WHERE id=?',
                   (state, stamp(), 'Stopped by operator.' if state=='paused' else '', ident))
        cat.event(db, 'historical_' + action + '_requested', None, {'job':ident,'state':state})
    if action == 'resume':
        jobs.publish(ident, 'historical', 'archive', 'queued', 'Resuming')
    jobs.wake.set()
    return {'state':state}


def accept(cat, ident, confirmed=False):
    if not confirmed: raise ValueError('Explicit operator acceptance is required.')
    with cat.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        job = db.execute("SELECT state,request,created FROM jobs WHERE id=? AND kind='historical'", (ident,)).fetchone()
        filed = db.execute("SELECT count(*) FROM historical_items WHERE job_id=? AND state='filed'", (ident,)).fetchone()[0]
        if not job or job['state']!='completed' or json.loads(job['request']).get('full') or not filed:
            raise ValueError('Accept a completed controlled subset with at least one verified filing.')
        for held in db.execute("SELECT request,updated FROM jobs WHERE kind='historical' AND state='paused'"):
            request = json.loads(held['request'])
            if request.get('full') and not request.get('recovery_accepted') and job['created'] <= held['updated']:
                raise ValueError('Accept a controlled sample run after the full job was paused.')
        db.execute('INSERT OR REPLACE INTO historical_acceptance VALUES(1,?,?)', (ident,stamp()))
    return {'accepted': True}


def retry(cat, name, confirmed=False):
    if not confirmed or not root_name(name): raise ValueError('Confirm a valid root image.')
    with cat.connect() as db:
        n = db.execute("""UPDATE historical_items SET state='pending',error='',updated=?
          WHERE path_key=? AND state IN ('exception','failure')""", (stamp(),name.casefold())).rowcount
        if not n: raise ValueError('No historical exception or failure to retry.')
    return {'ok':True}


def _move(cat, ident, name, relative, *, route_conflicts=False):
    """Reuse verified publication and deletion, keeping the same catalogue identity."""
    key = name.casefold()
    source = cat.path('archive', name)
    dest = cat.path('archive', relative)
    if relative == name or '/' not in relative: raise ReviewRequired('Invalid historical destination.')
    with filing_lock(cat):
        with cat.connect() as db:
            move = db.execute('SELECT * FROM historical_moves WHERE path_key=?', (key,)).fetchone()
            asset = db.execute('SELECT * FROM assets WHERE id=?', (ident,)).fetchone()
            if not asset or not asset['sha256']: raise ValueError('Verified catalogue content required.')
            sha = asset['sha256']
            if move:
                if move['asset_id'] != ident or move['sha256'] != sha:
                    raise ReviewRequired('Historical move identity changed.')
                relative = move['destination']; dest = cat.path('archive', relative)
                stage = cat.path('archive', move['stage']); op = move['id']
                if move['state']=='cleaned' and source.exists():
                    raise ReviewRequired('A source reappeared after filing. Inspect it manually.')
                if move['state']=='planned' and dest.exists():
                    raise ReviewRequired('An unverified destination appeared. No file was overwritten.')
            else:
                if asset['path_key'] != key: raise ReviewRequired('Source catalogue path changed.')
                def occupied(path):
                    return cat.path('archive',path).exists() or db.execute(
                        "SELECT 1 FROM assets WHERE root='archive' AND path_key=?",
                        (path.casefold(),)).fetchone() is not None
                if occupied(relative) and route_conflicts:
                    # Individual recovery preserves the original filename. Use a
                    # dated subdirectory when a different archive item owns it.
                    from datetime import date
                    try:
                        day = date.fromisoformat((asset['image_date'] or '')[:10]).isoformat()
                    except ValueError:
                        day = None
                    parent, filename = relative.rsplit('/',1)
                    original = relative
                    prefix = f'{parent}/{day}' if day else parent
                    candidates = ([f'{prefix}/{filename}'] if day else []) + [
                        f'{prefix}/{sha[:12]}/{filename}', f'{prefix}/{sha}/{filename}']
                    relative = next((p for p in candidates
                                     if len(str(cat.roots['archive'] / p)) <= 240 and not occupied(p)), original)
                    if relative != original:
                        dest = cat.path('archive',relative)
                        cat.event(db, 'historical_destination_disambiguated', ident,
                                  {'requested':original,'destination':relative})
                if occupied(relative):
                    raise ReviewRequired('Destination filename conflict. No file was overwritten.')
                op = str(uuid.uuid4()); stage_rel = relative + '.' + op + '.partial'
                stage = cat.path('archive', stage_rel)
                db.execute('INSERT INTO historical_moves VALUES(?,?,?,?,?,?,?,?)',
                           (op,key,ident,relative,stage_rel,sha,'planned',stamp()))

        def checkpoint(state):
            with cat.connect() as db:
                db.execute('UPDATE historical_moves SET state=?,updated=? WHERE id=?', (state,stamp(),op))
                cat.event(db, 'historical_' + state, ident, {'operation':op,'source':name,'destination':relative})

        if source.exists() and digest(source) != sha: raise ReviewRequired('Source content changed.')
        if not source.exists() and (not dest.is_file() or digest(dest)!=sha):
            raise OSError('Neither a verified source nor destination is available.')
        publish_verified(source, dest, stage, sha, checkpoint)
        # Publication creates a new file whose timestamp can differ from the
        # source. Record the verified destination's facts for previews and reads.
        destination_stat = dest.stat()
        with cat.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT path_key,sha256 FROM assets WHERE id=?', (ident,)).fetchone()
            if row['sha256'] != sha or row['path_key'] not in (key, relative.casefold()):
                raise ReviewRequired('Catalogue changed during filing.')
            db.execute('UPDATE assets SET path=?,path_key=?,size=?,mtime_ns=? WHERE id=?',
                       (relative,relative.casefold(),destination_stat.st_size,destination_stat.st_mtime_ns,ident))
            db.execute("UPDATE historical_moves SET state='indexed',updated=? WHERE id=?", (stamp(),op))
            cat.event(db, 'historical_indexed', ident, {'operation':op,'source':name,'destination':relative})
        if source.exists(): remove_verified(source, sha)
        if source.exists(): raise OSError('Source removal could not be verified.')
        if digest(dest) != sha: raise OSError('Destination verification failed.')
        with cat.connect() as db:
            db.execute("UPDATE historical_moves SET state='cleaned',updated=? WHERE id=?", (stamp(),op))
            db.execute("""UPDATE historical_items SET state='filed',destination=?,error='',updated=?
              WHERE path_key=?""", (relative,stamp(),key))
            cat.event(db, 'historical_filed', ident, {'operation':op,'source':name,'destination':relative})
            db.execute("UPDATE exceptions SET resolved=1 WHERE asset_id=? AND reason LIKE 'Historical archive: %'", (ident,))
            # A recovery may have filed an item belonging to a paused full job.
            # Preserve its old outcome in the audit trail before reconciling it.
            prior = db.execute("""SELECT i.job_id,i.state,i.error FROM job_items i JOIN jobs j ON j.id=i.job_id
              WHERE i.item=? AND i.state IN ('pending','error') AND j.kind='historical'
              AND json_extract(j.request,'$.full')=1 AND j.state='paused'""", (name,)).fetchall()
            for previous in prior:
                cat.event(db,'historical_checkpoint_reconciled',ident,dict(previous))
                db.execute("UPDATE job_items SET state='done',error='' WHERE job_id=? AND item=?",
                           (previous['job_id'],name))
        forget_source(cat,name)
    return relative


def process_item(jobs, name, reviewed_only=False):
    cat = jobs.catalogue
    if not root_name(name): raise ReviewRequired('Only direct archive images may be processed.')
    key = name.casefold()
    with cat.connect() as db:
        move = db.execute('SELECT * FROM historical_moves WHERE path_key=?', (key,)).fetchone()
        row = db.execute("SELECT id FROM assets WHERE root='archive' AND path_key=?", (key,)).fetchone()
    if move:
        if reviewed_only:
            item = cat.get(move['asset_id'])
            from .semantic import quality
            if (item['status'] != 'reviewed' or quality(item,cat.data) or
                    item['category'].split('/')[0] not in cat.taxonomy()['subjects']):
                raise ReviewRequired('Catalogue approval changed. Review and save this image before filing.')
        _move(cat, move['asset_id'], name, move['destination'])
        return
    if not cat.path('archive', name).is_file(): raise ReviewRequired('Root source is missing.')
    ident = cat.index('archive', name)
    with cat.connect() as db:
        db.execute('UPDATE historical_items SET asset_id=?,updated=? WHERE path_key=?', (ident,stamp(),key))
    item = cat.get(ident)
    from .semantic import quality
    from .batches import assess_classification
    # Reviewed, complete catalogue metadata is already authoritative.
    fields = {k:item[k] for k in ('title','description','category','tags','details')}
    usable = (item['status']=='reviewed' and not quality(item,cat.data)
              and item['category'].split('/')[0] in cat.taxonomy()['subjects'])
    if reviewed_only and not usable:
        raise ReviewRequired('Catalogue approval changed. Review and save this image before filing.')
    if not usable:
        result = item.get('suggestion')
        if not result and item.get('enrichment'):
            p = item['enrichment']['payload']
            v = p.get('values', {})
            result = dict(v, short_name=v.get('title',''), confidence=p.get('confidence'),
                          uncertainty=p.get('uncertainty',''), origin_evidence=p.get('origin_evidence',''))
        if not result:
            path = cat.content(ident)
            evidence = cat.inspect_provenance(ident)['source']
            result, model = jobs.classifier(path)
            from .source_metadata import with_origin_evidence
            result = with_origin_evidence(result, evidence)
            with cat.connect() as db:
                db.execute('INSERT OR REPLACE INTO suggestions VALUES(?,?,?,?)', (ident,dump(result),model,stamp()))
                cat.store_enrichment(db,ident,result,model,item)
                cat.event(db,'historical_suggested',ident,{'model':model})
        if not isinstance(result,dict): raise ReviewRequired('No usable saved analysis.')
        fields, blocking, concerns = assess_classification(
            dict(item, status='needs_review'), result, cat.data, cat.taxonomy()['subjects'])
        if 'Description needs review' in blocking:
            # A few saved responses omitted the description. Repair only that
            # field once, keeping the original analysis and its provenance.
            with cat.connect() as db:
                attempted = db.execute("""SELECT 1 FROM events WHERE asset_id=?
                  AND action='historical_description_repair'
                  AND json_extract(detail,'$.method')='description_schema_v1' LIMIT 1""", (ident,)).fetchone()
            if not attempted:
                path = cat.content(ident)
                fresh, model = jobs.classifier(path, description_only=True)
                repaired = str(fresh.get('description') or '').strip() if isinstance(fresh, dict) else ''
                with cat.connect() as db:
                    cat.event(db,'historical_description_repair',ident,
                              {'model':model,'method':'description_schema_v1','original':result,
                               'response':fresh,'applied':bool(repaired)})
                    if repaired:
                        result = dict(result, description=repaired)
                        db.execute('UPDATE suggestions SET payload=? WHERE asset_id=?', (dump(result),ident))
                        cat.store_enrichment(db,ident,result,model,item)
                fields, blocking, concerns = assess_classification(
                    dict(item, status='needs_review'), result, cat.data, cat.taxonomy()['subjects'])
        if blocking: raise ReviewRequired('Semantic review required: ' + '; '.join(blocking))
        decision = {'concerns':concerns, 'authority':'historical_operator_authorisation'}
        # Keep existing field provenance and label only changed fields as policy approval.
        details = dict(fields['details'])
        provenance = dict(item.get('details',{}).get('field_provenance',{}))
        for field in ('title','description','category','tags'):
            if fields[field] != item[field]:
                provenance[field] = {'authority':'historical_policy','source':'saved_analysis'}
        for field in ('asset_type','origin','secondary_categories','collections','entities'):
            if details.get(field) != item.get('details',{}).get(field):
                provenance[field] = {'authority':'historical_policy','source':'saved_analysis'}
        details['field_provenance'] = provenance
        with cat.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            live = db.execute('SELECT title,description,category,tags,status FROM assets WHERE id=?', (ident,)).fetchone()
            detail = db.execute('SELECT details FROM asset_details WHERE asset_id=?', (ident,)).fetchone()
            if (live['title'],live['description'],live['category'],json.loads(live['tags'])) != (
                    item['title'],item['description'],item['category'],item['tags']) or (
                    live['status'] != item['status'] or
                    (json.loads(detail[0]) if detail else {}) != item.get('details',{})):
                raise ReviewRequired('Catalogue changed during analysis.')
            db.execute("UPDATE assets SET title=?,description=?,category=?,tags=?,status='reviewed' WHERE id=?",
                       (fields['title'],fields['description'],fields['category'],dump(fields['tags']),ident))
            store_details(db,ident,details)
            cat.event(db,'historical_approved',ident,{'before':{k:item[k] for k in ('title','description','category','tags')},
                      'policy_version':3,'decision':decision,'after':fields})
        item = cat.get(ident)
    # Preserve the original physical filename, including legacy names.
    plan = filing_proposal(cat,item,item.get('details'),source_root='archive',preserve_filename=True)
    _move(cat, ident, name, plan['relative'], route_conflicts=reviewed_only)


def process(jobs, ident):
    cat = jobs.catalogue
    session = str(uuid.uuid4())
    with cat.connect() as db:
        db.execute('INSERT INTO historical_sessions VALUES(?,?,?,NULL)', (session,ident,time.time()))
    try:
        _process(jobs, ident)
    finally:
        with cat.connect() as db:
            db.execute('UPDATE historical_sessions SET ended=? WHERE id=?', (time.time(),session))


def _process(jobs, ident):
    cat = jobs.catalogue
    with cat.connect() as db:
        done,total = db.execute("SELECT coalesce(sum(state IN ('done','error')),0),count(*) FROM job_items WHERE job_id=?", (ident,)).fetchone()
        request = json.loads(db.execute('SELECT request FROM jobs WHERE id=?',(ident,)).fetchone()[0])
    while not jobs.stop.is_set():
        with cat.connect() as db:
            # Serialize state checking and claiming with the stop transaction.
            db.execute('BEGIN IMMEDIATE')
            state = db.execute('SELECT state FROM jobs WHERE id=?', (ident,)).fetchone()[0]
            if state != 'running': break
            row = db.execute("SELECT item FROM job_items WHERE job_id=? AND state='pending' ORDER BY item LIMIT 1", (ident,)).fetchone()
            if not row: break
            name = row[0]
            db.execute("UPDATE job_items SET state='running' WHERE job_id=? AND item=?", (ident,name))
            db.execute("""UPDATE historical_items SET state='processing',updated=? WHERE path_key=?
              AND state NOT IN ('exception','failure')""", (stamp(),name.casefold()))
        with cat.connect() as db:
            state = db.execute('SELECT state FROM jobs WHERE id=?', (ident,)).fetchone()[0]
        if state != 'running' or jobs.stop.is_set():
            with cat.connect() as db:
                db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND item=?", (ident,name))
                db.execute("UPDATE historical_items SET state='pending',updated=? WHERE path_key=? AND state='processing'",
                           (stamp(),name.casefold()))
            break
        jobs.publish(ident,'historical','archive','working','Processing ' + name,done,total)
        try:
            from operation_state import reporting
            with reporting(lambda state, stage, message: jobs.publish(ident,'historical','archive',state,stage,done,total,message)):
                process_item(jobs,name,reviewed_only=bool(request.get('reviewed_only')))
            status, error = 'done', ''
        except Exception as exc:
            error = str(exc)[:1000]
            with cat.connect() as db:
                incomplete = db.execute("SELECT state FROM historical_moves WHERE path_key=? AND state<>'cleaned'",
                                        (name.casefold(),)).fetchone()
                if incomplete:
                    db.execute("UPDATE job_items SET state='pending',error=? WHERE job_id=? AND item=?", (error,ident,name))
                    db.execute("UPDATE historical_items SET state='pending',error=?,updated=? WHERE path_key=?",
                               (error,stamp(),name.casefold()))
                    db.execute("UPDATE jobs SET state='paused',error=?,updated=? WHERE id=?",
                               ('Filing recovery required: '+error,stamp(),ident))
                    cat.event(db, 'historical_recovery_paused', None, {'job':ident,'stage':incomplete['state']})
                    return
            if isinstance(exc, ReviewRequired):
                status = 'error'
                _problem(cat,name,'exception',error)
            elif any(term in error.lower() for term in ('gpu admission','gpu work is paused','rust host','residency',
                    'calibrat','resource admission','resource unavailable','lease denied')):
                with cat.connect() as db:
                    db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND item=?", (ident,name))
                    db.execute("UPDATE historical_items SET state='pending',updated=? WHERE path_key=?", (stamp(),name.casefold()))
                    db.execute("UPDATE jobs SET state='paused',error=?,updated=? WHERE id=?", (error,stamp(),ident))
                return
            else:
                status = 'error'
                _problem(cat,name,'failure',error)
        with cat.connect() as db:
            db.execute('UPDATE job_items SET state=?,error=? WHERE job_id=? AND item=?', (status,error,ident,name))
            db.execute('UPDATE jobs SET updated=? WHERE id=?', (stamp(),ident))
        done += 1
    with cat.connect() as db:
        stopped = db.execute("UPDATE jobs SET state='paused',error='Stopped by operator.',updated=? WHERE id=? AND state='stopping'", (stamp(),ident)).rowcount
        if stopped: cat.event(db, 'historical_stop_boundary', None, {'job':ident})
        if jobs.stop.is_set():
            db.execute("""UPDATE jobs SET state='paused',error='Interrupted; resume explicitly.',updated=?
              WHERE id=? AND state='running'""", (stamp(),ident))
        else:
            db.execute("UPDATE jobs SET state='completed',updated=? WHERE id=? AND state='running'", (stamp(),ident))


def _problem(cat, name, state, error):
    with cat.connect() as db:
        row = db.execute('SELECT asset_id FROM historical_items WHERE path_key=?', (name.casefold(),)).fetchone()
        db.execute('UPDATE historical_items SET state=?,error=?,updated=? WHERE path_key=?',
                   (state,error[:1000],stamp(),name.casefold()))
        if row and row[0]:
            db.execute('INSERT OR REPLACE INTO exceptions VALUES(?,?,?,0)',
                       (row[0],'Historical archive: ' + error[:950],stamp()))
