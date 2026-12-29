"""Recover pending Inbox filing from durable analysis and catalogue records."""
import hashlib
import uuid

from . import batches, preparation
from .catalogue import stamp

_namespace = uuid.UUID('d60260f1-23e5-4c89-8d70-ec0dbd59b185')


def pending_ids(db):
    # A completed item can be recovered even when its parent job was interrupted.
    # Explicit deferrals, linked files and active/interrupted filing stay excluded.
    return [r[0] for r in db.execute("""SELECT a.id FROM assets a
        JOIN asset_lifecycle l ON l.id=a.id JOIN suggestions s ON s.asset_id=a.id
        WHERE a.root='inbox' AND l.state IN ('awaiting_approval','ready_to_file')
        AND EXISTS (SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id
          WHERE i.item=a.id AND i.state='done' AND j.kind='classify'
          AND NOT EXISTS (SELECT 1 FROM batch_deferrals d WHERE d.job_id=j.id AND d.asset_id=a.id))
        AND NOT EXISTS (SELECT 1 FROM filing_batch_exclusions e WHERE e.asset_id=a.id)
        AND NOT EXISTS (SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id
          WHERE i.item=a.id AND j.kind IN ('file','cleanup')
          AND j.state IN ('queued','running','paused') AND i.state IN ('pending','running','error'))
        ORDER BY a.id""")]


def fingerprint(ids):
    h = hashlib.sha256()
    for ident in ids:
        h.update(ident.encode('ascii') + b'\n')
    return h.hexdigest()


def discover(cat):
    with cat.connect() as db:
        ids = pending_ids(db)
    return {'count':len(ids), 'fingerprint':fingerprint(ids)}


def snapshot(cat):
    # Stable across restarts; freeze membership for the existing guarded workflow.
    with cat.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        ids = pending_ids(db)
        digest = fingerprint(ids)
        if not ids: return {'count':0, 'fingerprint':digest}
        batch = str(uuid.uuid5(_namespace, digest))
        if not db.execute('SELECT 1 FROM filing_batches WHERE id=?',(batch,)).fetchone():
            db.execute('INSERT INTO filing_batches VALUES(?,?)',(batch,stamp()))
            db.executemany('INSERT INTO filing_batch_items VALUES(?,?)',((batch,i) for i in ids))
    return {'batch':batch, 'count':len(ids), 'fingerprint':digest}


def start(cat):
    result = snapshot(cat)
    if result['count']:
        result['run'] = preparation.start(cat,result['batch'])['id']
    return result


def checked_snapshot(cat, batch):
    _, ids, _ = batches.members(cat,batch)
    if str(uuid.uuid5(_namespace, fingerprint(sorted(ids)))) != batch:
        raise ValueError('Not a recovered pending batch.')
    return ids


def status(batch, run):
    state = preparation.status(batch,run)
    result = {k:state[k] for k in ('state','phase','done','total')}
    if state['state']=='failed': result['error']=state['error']
    if state['state']=='completed':
        items, plans = state['data']['items'], state['prepared']['plans']
        ready = sum(not i['deferred'] and not i['filed'] and not i['blocking']
                    and plans.get(i['id'],{}).get('token')==i['token'] for i in items)
        result.update(count=len(items),ready=ready,unready=len(items)-ready,
                      authorization=state['prepared']['authorization'] if ready==len(items) else None)
    return result


def page(batch, run, offset):
    state = preparation.status(batch,run)
    if state['state']!='completed': raise ValueError('Preview is still running.')
    items, plans = state['data']['items'], state['prepared']['plans']
    offset = max(0,int(offset))
    return {'total':len(items), 'offset':offset, 'items':[
        {'id':i['id'],'fields':i['fields'],'blocking':i['blocking'],'concerns':i['concerns'],
         'destination':plans.get(i['id'],{}).get('relative'),
         'error':state['prepared']['errors'].get(i['id'])}
        for i in items[offset:offset+40]]}


def submit(cat, jobs, batch, token, confirmed):
    if confirmed is not True: raise ValueError('Explicit filing approval is required.')
    if not jobs.allow_writes or not jobs.allow_cleanup:
        raise ValueError('Filing and verified Inbox cleanup must be enabled.')
    ids = checked_snapshot(cat,batch)
    entries = batches.take_prepared(batch,token,ids)
    destinations = {e['id']:e['destination'] for e in entries}
    job = jobs.submit('file',ids=ids,destinations=destinations,
                      approval={'batch':batch,'entries':entries})
    return {'job':job}
