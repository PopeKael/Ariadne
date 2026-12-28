"""Presentation and recovery decisions for durable IRL jobs."""

RESOURCE_TERMS = ('gpu', 'residency', 'calibrat', 'resource', 'admission', 'ollama')


def describe(state, error='', *, superseded=False):
    if state == 'paused':
        if superseded:
            return {'label':'Superseded', 'reason':'All selected images have already been processed.', 'resumable':False}
        if error.startswith('Interrupted;'):
            label = 'Interrupted by restart'
        elif error.startswith('Paused by operator'):
            label = 'Manually paused'
        elif any(term in error.lower() for term in RESOURCE_TERMS):
            label = 'Waiting for resources or calibration'
        elif error:
            label = 'Failed · checkpoint retained'
        else:
            label = 'Paused · reason not recorded'
        return {'label':label, 'reason':error, 'resumable':True}
    return {'label':{'queued':'Queued','running':'Processing','completed':'Completed',
                     'cancelled':'Cancelled','failed':'Failed'}.get(state,state),
            'reason':error, 'resumable':False}


def superseded(db, ident, kind):
    if kind != 'classify': return False
    row = db.execute("""SELECT count(*),sum(CASE WHEN a.id IS NULL OR
        (a.status NOT IN ('reviewed','source_removed') AND s.asset_id IS NULL) THEN 1 ELSE 0 END)
        FROM job_items i LEFT JOIN assets a ON a.id=i.item
        LEFT JOIN suggestions s ON s.asset_id=i.item WHERE i.job_id=?""", (ident,)).fetchone()
    return bool(row[0] and row[1] == 0)
