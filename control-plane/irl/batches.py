"""Review durable analysis groups using saved results only."""
import hashlib
import re
from pathlib import Path

from .catalogue import dump, stamp, store_details
from .semantic import assess_title, proposal, quality


def candidate(item, result):
    """Prepare the same proposed fields for individual and batch review."""
    if item['status'] == 'reviewed':
        return {k: item[k] for k in ('title','description','category','tags','details')}
    p = proposal(result, item)['values']
    d = dict(item.get('details') or {})
    provenance = d.get('field_provenance', {})
    title = item['title']
    filename = Path(item.get('original_filename') or item['path']).stem
    identifier = bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*\d[A-Za-z0-9_-]*', title))
    if ('title' not in provenance and not identifier and (title == filename or assess_title(title, d.get('asset_type')) != 'meaningful')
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


def describe(cat, ident):
    item = cat.get(ident)
    result = item.get('suggestion') or {}
    filed = bool(item.get('filing_links')) or item['status'] == 'source_removed'
    fields = candidate(item, result) if result or item['status']=='reviewed' else None
    hard, concerns = [], []
    if not fields or item['root'] != 'inbox' or item['status'] not in ('needs_review','analysed','reviewed'):
        hard.append('No pending Inbox analysis or approved metadata.')
    if fields:
        allowed = cat.taxonomy()['subjects']
        if fields['category'].split('/')[0] not in allowed:
            hard.append('Choose an enabled classification.')
        for issue in quality(dict(item, **fields), cat.data):
            if issue in ('Unresolved uncertainty requires review','Classification uncertainty requires review'):
                concerns.append(issue)
            else:
                hard.append(issue)
    if filed: hard.append('Already filed or linked to an archive copy.')
    with cat.connect() as db:
        exception = db.execute('SELECT reason FROM exceptions WHERE asset_id=? AND resolved=0',(ident,)).fetchone()
    if exception: hard.append('Unresolved exception: '+exception[0])
    token = hashlib.sha256(dump({'id':ident,'status':item['status'],'fields':fields,
                                 'suggestion':result,'links':item['filing_links']}).encode()).hexdigest()
    return {'id':ident,'status':item['status'],'filed':filed,'title':item['title'],
            'fields':fields,'concerns':concerns,'blocking':hard,'token':token,
            'confidence':result.get('confidence'),'uncertainty':result.get('uncertainty','')}


def members(cat, job):
    with cat.connect() as db:
        row = db.execute('SELECT * FROM jobs WHERE id=? AND kind=?',(job,'classify')).fetchone()
        if not row or row['state'] != 'completed': raise ValueError('Select a completed analysis batch.')
        ids = [r[0] for r in db.execute('SELECT item FROM job_items WHERE job_id=? ORDER BY rowid',(job,))]
        if not ids or len(ids)>100: raise ValueError('Batch results support 1–100 images per group.')
        deferred = {r[0] for r in db.execute('SELECT asset_id FROM batch_deferrals WHERE job_id=?',(job,))}
    return dict(row), ids, deferred


def list_batches(cat):
    with cat.connect() as db:
        rows = db.execute("""SELECT j.id,j.created,count(i.item) AS total FROM jobs j
            JOIN job_items i ON i.job_id=j.id WHERE j.kind='classify' AND j.state='completed'
            GROUP BY j.id HAVING count(i.item) BETWEEN 1 AND 100 ORDER BY j.created DESC LIMIT 30""").fetchall()
        return [dict(r) for r in rows]


def results(cat, job):
    row, ids, deferred = members(cat, job)
    return {'id':job,'created':row['created'],'items':[dict(describe(cat,i), deferred=i in deferred) for i in ids]}


def defer(cat, job, ids, value):
    _, group, _ = members(cat,job)
    if not isinstance(ids,list) or not ids or not set(ids).issubset(group): raise ValueError('Select images in this batch.')
    with cat.connect() as db:
        for ident in set(ids):
            if value is True:
                db.execute('INSERT OR IGNORE INTO batch_deferrals VALUES(?,?,?)',(job,ident,stamp()))
            else:
                db.execute('DELETE FROM batch_deferrals WHERE job_id=? AND asset_id=?',(job,ident))
    return {'ok':True}


def approve(cat, job, entries):
    _, group, deferred = members(cat,job)
    if not isinstance(entries,list) or not 1 <= len(entries) <= 100: raise ValueError('Select eligible images.')
    ids = [e['id'] for e in entries]
    if len(set(ids)) != len(ids) or not set(ids).issubset(group) or set(ids) & deferred:
        raise ValueError('Batch selection changed or includes deferred images.')
    # Lock before checking tokens so concurrent catalogue edits cannot be overwritten.
    with cat.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if any(db.execute('SELECT 1 FROM batch_deferrals WHERE job_id=? AND asset_id=?',(job,i)).fetchone() for i in ids):
            raise ValueError('A selected image was deferred. Refresh batch results.')
        prepared = []
        for entry in entries:
            item = describe(cat,entry['id'])
            if item['token'] != entry.get('token') or item['blocking']:
                raise ValueError('Metadata or filing state changed. Refresh batch results.')
            if item['concerns'] and entry.get('acknowledged') is not True:
                raise ValueError('Review and acknowledge classification concerns before filing.')
            prepared.append(item)
        for item in prepared:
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
    return ids
