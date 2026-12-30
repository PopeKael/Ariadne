"""Review durable analysis groups using saved results only."""
import hashlib
import re
import uuid
import secrets
import threading
import time
from pathlib import Path

from .catalogue import dump, stamp, store_details
from .semantic import assess_title, proposal, quality
from .filing_policy import machine_name, functional_state_name

_authorizations = {}
_authorization_lock = threading.Lock()


def authorize_prepared(job, plans):
    token = secrets.token_urlsafe(32)
    expected = {i:(p['token'],p['relative']) for i,p in plans.items()}
    with _authorization_lock:
        now = time.monotonic()
        for key in list(_authorizations):
            if _authorizations[key][0] < now: del _authorizations[key]
        _authorizations[token] = (now+900,job,expected)
    return token


def consume_authorization(job, entries, token):
    with _authorization_lock:
        record = _authorizations.get(token) if isinstance(token,str) else None
        actual = {e['id']:(e.get('token'),e.get('destination')) for e in entries}
        if not record or record[0]<time.monotonic() or record[1]!=job or record[2]!=actual:
            raise ValueError('Prepare and explicitly approve the current destinations again.')
        del _authorizations[token]


def take_prepared(job, token, ids):
    """Consume a complete server-held preview after explicit operator approval."""
    with _authorization_lock:
        record = _authorizations.get(token) if isinstance(token,str) else None
        if (not record or record[0]<time.monotonic() or record[1]!=job
                or set(record[2])!=set(ids)):
            raise ValueError('The complete batch needs a fresh, validated preview.')
        entries = [dict(id=i,token=record[2][i][0],destination=record[2][i][1],acknowledged=True)
                   for i in ids]
        del _authorizations[token]
        return entries


def candidate(item, result):
    """Prepare the same proposed fields for individual and batch review."""
    if item['status'] == 'reviewed':
        return {k: item[k] for k in ('title','description','category','tags','details')}
    p = proposal(result, item)['values']
    d = dict(item.get('details') or {})
    provenance = d.get('field_provenance', {})
    title = item['title']
    filename = Path(item.get('original_filename') or item['path']).stem
    state_name = functional_state_name(title) or functional_state_name(filename)
    if state_name and 'title' not in provenance: title = state_name
    identifier = (d.get('asset_type') in ('overlay','production thumbnail') and not machine_name(title)
                  and bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*\d[A-Za-z0-9_-]*', title)))
    if ('title' not in provenance and not identifier and (title == filename or machine_name(title) or assess_title(title, d.get('asset_type')) != 'meaningful')
            and p.get('title')):
        title = p['title']
    category = item['category']
    if not category and p.get('category'):
        category = p['category'] + ('/' + p['subcategory'] if p.get('subcategory') else '')
    for key in ('asset_type','secondary_categories','collections','origin'):
        if key in p and key not in provenance and (not d.get(key) or d.get(key) in ('image','unknown')):
            d[key] = p[key]
            if key == 'origin':
                d['origin_basis'] = 'inferred'
                d['origin_evidence'] = str(result.get('origin_evidence') or '')[:1000]
    return {'title':title, 'category':category, 'description':item['description'] or p.get('description',''),
            'tags':item['tags'] or p.get('tags',[]), 'details':d}


def assess_classification(item, result, data, subjects):
    """Shared Inbox and historical semantic review. Concerns require acknowledgement."""
    from .semantic import quality_findings
    fields = candidate(item, result) if result or item['status']=='reviewed' else None
    blocking, concerns = [], []
    if fields:
        if fields['category'].split('/')[0] not in subjects:
            blocking.append('Choose an enabled classification.')
        hard, warnings = quality_findings(dict(item, **fields, suggestion=result), data)
        if ('Description needs review' in hard and item['status']=='reviewed'
                and bool(fields.get('description','').strip())
                and fields.get('details',{}).get('field_provenance',{}).get('description',{}).get('authority')=='operator_approved'):
            hard.remove('Description needs review')
            concerns.append('Approved description is shorter than the recommended minimum. Edit it or acknowledge it when filing.')
        blocking.extend(hard)
        concerns.extend(warnings)
    else:
        blocking.append('No saved analysis or approved metadata.')
    return fields, blocking, concerns



def continuation_info(cat, ident):
    """Discover a previously indexed filing without approving or changing it."""
    with cat.connect() as db:
        row=db.execute("""SELECT a.root,a.status,a.path,a.sha256,o.id operation,
            o.destination,o.sha256 op_sha,o.state,b.path archive_path,b.sha256 archive_sha,e.reason
            FROM assets a JOIN operations o ON o.asset_id=a.id
            JOIN asset_links l ON l.source_id=a.id AND l.relation='filed_as'
            JOIN assets b ON b.id=l.target_id AND b.root='archive'
            LEFT JOIN exceptions e ON e.asset_id=a.id AND e.resolved=0
            WHERE a.id=? AND o.state IN ('planned','verified_stage','verified_destination','indexed','retained')
            ORDER BY o.updated DESC LIMIT 1""",(ident,)).fetchone()
    if not row or row['root']!='inbox' or row['status']!='reviewed': return None
    if not row['sha256'] or row['sha256']!=row['op_sha'] or row['sha256']!=row['archive_sha']: return None
    if row['destination'].casefold()!=row['archive_path'].casefold(): return None
    reason=row['reason']
    if reason and not (reason.startswith('Filing approval disputed.') or reason.startswith('Filing requires attention:')):
        return None
    return dict(row)


def continuation_plan(cat, info):
    from .catalogue import digest
    from .filing_policy import validate_filename
    relative=info['destination']
    filename=Path(relative).name
    validate_filename(filename)
    destination=cat.path('archive',relative)
    if not destination.is_file() or digest(destination)!=info['sha256']:
        raise ValueError('Existing archive copy failed SHA-256 verification. Source retained.')
    source=cat.path('inbox',info['path'])
    recovery=cat.data/'retained-inbox'/(info['operation']+'.original')
    if source.exists():
        if source.samefile(destination) or digest(source)!=info['sha256']:
            raise ValueError('Incoming source failed SHA-256 verification. Source retained.')
    elif not recovery.is_file() or digest(recovery)!=info['sha256']:
        raise ValueError('Neither the incoming source nor a verified recovery copy is available.')
    if recovery.exists() and digest(recovery)!=info['sha256']:
        raise ValueError('Existing recovery copy failed SHA-256 verification.')
    return dict(relative=relative,filename=filename,duplicate=True)


def describe(cat, ident, filing_job=None):
    item = cat.get(ident)
    if filing_job and item['lifecycle']=='filing':
        with cat.connect() as db:
            own = db.execute("""SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id
                WHERE i.item=? AND j.id=? AND j.kind='file' AND j.state='running'""",
                (ident,filing_job)).fetchone()
        if own: item = dict(item,lifecycle='awaiting_approval')
    result = item.get('suggestion') or {}
    if result and item['status'] in ('indexed','unverified'):
        item = dict(item,status='needs_review')
    continuation = continuation_info(cat,ident)
    filed = (bool(item.get('filing_links')) or item['status'] == 'source_removed') and not continuation
    fields, hard, concerns = assess_classification(item, result, cat.data, cat.taxonomy()['subjects'])
    if not fields or item['root'] != 'inbox' or item['status'] not in ('needs_review','analysed','reviewed'):
        hard.append('No pending Inbox analysis or approved metadata.')
    if continuation:
        hard.clear()
        concerns.clear()
    if filed: hard.append('Already filed or linked to an archive copy.')
    if not continuation and item['lifecycle'] in ('filing','cleanup_pending','exception'):
        hard.append('Lifecycle requires attention: '+item['lifecycle']+'.')
    with cat.connect() as db:
        exception = db.execute('SELECT reason FROM exceptions WHERE asset_id=? AND resolved=0',(ident,)).fetchone()
    if exception and not continuation: hard.append('Unresolved exception: '+exception[0])
    token = hashlib.sha256(dump({'id':ident,'status':item['status'],'fields':fields,
                                 'suggestion':result,'links':item['filing_links'],'continuation':continuation}).encode()).hexdigest()
    return {'id':ident,'status':item['status'],'filed':filed,'title':item['title'],
            'fields':fields,'concerns':concerns,'blocking':hard,'token':token,'continuation':bool(continuation),
            'confidence':None if item['status']=='reviewed' else result.get('confidence'),
            'uncertainty':'' if item['status']=='reviewed' else result.get('uncertainty','')}


def members(cat, job):
    with cat.connect() as db:
        row = db.execute('SELECT * FROM jobs WHERE id=? AND kind=?',(job,'classify')).fetchone()
        if row:
            if row['state'] != 'completed': raise ValueError('Select a completed analysis batch.')
            ids = [r[0] for r in db.execute('SELECT item FROM job_items WHERE job_id=? ORDER BY item',(job,))]
        else:
            row = db.execute('SELECT * FROM filing_batches WHERE id=?',(job,)).fetchone()
            if not row: raise ValueError('Batch not found.')
            ids = [r[0] for r in db.execute('SELECT asset_id FROM filing_batch_items WHERE batch_id=? ORDER BY asset_id',(job,))]
        if not ids: raise ValueError('Batch is empty.')
        deferred = {r[0] for r in db.execute('SELECT asset_id FROM batch_deferrals WHERE job_id=?',(job,))}
        deferred.update(r[0] for r in db.execute('SELECT asset_id FROM filing_batch_exclusions WHERE batch_id=?',(job,)))
    return dict(row), ids, deferred


def list_batches(cat):
    with cat.connect() as db:
        rows = db.execute("""SELECT j.id,j.created,count(i.item) AS total FROM jobs j
            JOIN job_items i ON i.job_id=j.id WHERE j.kind='classify' AND j.state='completed'
            GROUP BY j.id HAVING count(i.item) BETWEEN 1 AND 10000""").fetchall()
        groups = db.execute('''SELECT b.id,b.created,count(i.asset_id) AS total FROM filing_batches b
            JOIN filing_batch_items i ON i.batch_id=b.id GROUP BY b.id''').fetchall()
    return sorted([dict(r) for r in [*rows,*groups]],key=lambda r:r['created'],reverse=True)[:30]


def create(cat, ids):
    if not isinstance(ids,list) or not 1 <= len(ids) <= 10000 or len(set(ids)) != len(ids):
        raise ValueError('Select between 1 and 10000 distinct images.')
    items = selection_state(cat,ids)
    if len(items)!=len(ids): raise ValueError('A selected image no longer exists.')
    for item in items:
        if item['root'] != 'inbox' or item['status']=='source_removed' or (item['linked_asset'] and not continuation_info(cat,item['id'])):
            raise ValueError('Only unfiled Inbox images may be selected.')
    ident = str(uuid.uuid4())
    with cat.connect() as db:
        db.execute('INSERT INTO filing_batches VALUES(?,?)',(ident,stamp()))
        db.executemany('INSERT INTO filing_batch_items VALUES(?,?)',((ident,i) for i in ids))
    return {'id':ident}


def selection_state(cat, ids):
    if not isinstance(ids,list) or len(ids)>10000 or any(not isinstance(i,str) for i in ids):
        raise ValueError('Invalid selection.')
    rows = []
    with cat.connect() as db:
        for start in range(0,len(ids),500):
            part = ids[start:start+500]
            sql = '''SELECT a.id,a.root,a.status,a.title,a.path,
                (SELECT state FROM asset_lifecycle w WHERE w.id=a.id) lifecycle,
                (SELECT target_id FROM asset_links l WHERE l.source_id=a.id AND l.relation='filed_as' LIMIT 1) linked_asset,
                EXISTS(SELECT 1 FROM suggestions s WHERE s.asset_id=a.id) has_suggestion
                FROM assets a WHERE a.id IN (''' + ','.join('?' for _ in part) + ')'
            for row in db.execute(sql,part):
                item = dict(row); item['filename'] = Path(item.pop('path')).name
                workflow = {'filed':'filed','ready_to_file':'filing','awaiting_approval':'review',
                            'awaiting_analysis':'analysis'}.get(item['lifecycle'],'other')
                if item['lifecycle'] in ('exception','cleanup_pending') and continuation_info(cat,item['id']):
                    workflow='filing'
                    item['continuation']=True
                item['workflow'] = workflow
                if workflow=='review' and item['has_suggestion']:
                    full = cat.get(item['id'])
                    item['display_title'] = candidate(full,full['suggestion'])['title']
                else: item['display_title'] = item['title']
                rows.append(item)
    return rows


def results(cat, job):
    row, ids, deferred = members(cat, job)
    return {'id':job,'created':row['created'],'items':[dict(describe(cat,i), deferred=i in deferred) for i in ids]}


def prepare(cat, job, *, entries=None, progress=None):
    """Validate the selected group's destinations in filing order without writing files."""
    from .filing import plan_asset
    _, ids, deferred = members(cat,job)
    plans, errors, reserved, hashes = {}, {}, set(), {}
    for number, ident in enumerate(ids, 1):
        if progress: progress('destinations', number - 1, len(ids))
        if ident in deferred: continue
        entry = entries[ident] if entries is not None else describe(cat,ident)
        if entry['blocking']: continue
        try:
            item = dict(cat.get(ident), **entry['fields'])
            sha = item['sha256']
            if sha and sha in hashes and not entry['continuation']:
                plan = dict(hashes[sha],duplicate=True)
            else:
                plan = (continuation_plan(cat,continuation_info(cat,ident)) if entry['continuation']
                        else plan_asset(cat,ident,item_override=item,reserved=reserved))
                reserved.add(plan['relative'])
                if sha: hashes[sha] = plan
            plans[ident] = dict(plan,token=entry['token'],sha256=sha,concerns=entry['concerns'])
        except (ValueError, OSError, KeyError) as exc:
            errors[ident] = str(exc)
    if progress: progress('destinations', len(ids), len(ids))
    return {'plans':plans,'errors':errors,'authorization':authorize_prepared(job,plans) if plans else None}


def defer(cat, job, ids, value):
    _, group, _ = members(cat,job)
    if not isinstance(ids,list) or not ids or not set(ids).issubset(group): raise ValueError('Select images in this batch.')
    with cat.connect() as db:
        for ident in set(ids):
            if value is True:
                db.execute('INSERT OR IGNORE INTO filing_batch_exclusions VALUES(?,?,?)',(job,ident,stamp()))
            else:
                db.execute('DELETE FROM batch_deferrals WHERE job_id=? AND asset_id=?',(job,ident))
                db.execute('DELETE FROM filing_batch_exclusions WHERE batch_id=? AND asset_id=?',(job,ident))
    return {'ok':True}


def approve(cat, job, entries, *, filing_job=None, job_request=None):
    _, group, deferred = members(cat,job)
    if not isinstance(entries,list) or not entries: raise ValueError('Select eligible images.')
    ids = [e['id'] for e in entries]
    if len(set(ids)) != len(ids) or not set(ids).issubset(group) or set(ids) & deferred:
        raise ValueError('Batch selection changed or includes deferred images.')
    # Lock before checking tokens so concurrent catalogue edits cannot be overwritten.
    with cat.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if any(db.execute('SELECT 1 FROM batch_deferrals WHERE job_id=? AND asset_id=? UNION ALL SELECT 1 FROM filing_batch_exclusions WHERE batch_id=? AND asset_id=?',(job,i,job,i)).fetchone() for i in ids):
            raise ValueError('A selected image was deferred. Refresh batch results.')
        prepared = []
        for entry in entries:
            item = describe(cat,entry['id'],filing_job=filing_job)
            if item['token'] != entry.get('token') or item['blocking']:
                raise ValueError('Metadata or filing state changed. Refresh batch results.')
            if item['concerns'] and entry.get('acknowledged') is not True:
                raise ValueError('Review and acknowledge the displayed metadata concerns before filing.')
            prepared.append(item)
        for item in prepared:
            if item['continuation']:
                continuation=continuation_info(cat,item['id'])
                if not continuation: raise ValueError('Filing continuation changed. Refresh selection.')
                db.execute('UPDATE exceptions SET resolved=1 WHERE asset_id=? AND resolved=0',(item['id'],))
                cat.event(db,'filing_continuation_confirmed',item['id'],
                          {'batch':job,'operation':continuation['operation'],'destination':continuation['destination']})
            if item['status']=='reviewed': continue
            ident, fields = item['id'], item['fields']
            before = cat.get(ident)
            details = dict(fields['details'])
            provenance = dict(details.get('field_provenance',{}))
            for key in ('title','description','category','tags'):
                if fields[key] != before[key]:
                    provenance[key] = {'authority':'operator_approved','source':'batch_analysis','job':job}
            for key in ('asset_type','secondary_categories','collections','origin'):
                if details.get(key) != before['details'].get(key):
                    provenance[key] = {'authority':'operator_approved','source':'batch_analysis','job':job}
            details['field_provenance'] = provenance
            db.execute("UPDATE assets SET title=?,description=?,category=?,tags=?,status='reviewed' WHERE id=?",
                       (fields['title'],fields['description'],fields['category'],dump(fields['tags']),ident))
            store_details(db,ident,details)
            cat.event(db,'reviewed',ident,{'batch':job,'classification_acknowledged':bool(item['concerns']),
                      'before':{k:before[k] for k in ('title','description','category','tags','status','details')},
                      'after':dict(fields,status='reviewed')})
        if filing_job and job_request is not None:
            # Approval and its restart checkpoint must commit together.
            checkpoint = dict(job_request)
            checkpoint.pop('approval',None)
            db.execute('UPDATE jobs SET request=? WHERE id=?',(dump(checkpoint),filing_job))
    return ids
