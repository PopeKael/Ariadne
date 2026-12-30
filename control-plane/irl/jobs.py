"""Durable, single-worker queue. Jobs pause on restart and on inference denial."""
import json
import os
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from PIL import Image

from operation_state import registry, reporting
from .catalogue import dump, stamp
from .filing import file_asset, cleanup_inbox
from .job_state import describe, superseded
from .diagnostics import stage


class WorkerLock:
    """A process-scoped lock prevents two hosts from recovering the same queue."""
    def __init__(self, path):
        self.file = path.open('a+b')
        if self.file.seek(0, 2) == 0:
            self.file.write(b'0'); self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise

    def close(self):
        self.file.close()


class Jobs:
    def __init__(self, catalogue, classifier=None, allow_writes=False, allow_cleanup=False, maintenance=False, allow_unattended=False):
        self.catalogue = catalogue
        self.classifier = classifier
        self.allow_writes = allow_writes
        self.allow_cleanup = allow_cleanup and allow_writes
        self.allow_unattended = allow_unattended and self.allow_cleanup
        self.maintenance = maintenance
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.run, name='irl-worker', daemon=True)
        self.thread.start()

    @staticmethod
    def title(kind, root=''):
        return {'inventory': ('Inbox discovery' if root == 'inbox' else 'Archive discovery'),
                'scan': ('Inbox verification' if root == 'inbox' else 'Archive verification'),
                'classify': 'Image classification', 'file': 'Filing images',
                'historical': 'Historical archive processing',
                'enrich': 'Individual AI suggestions',
                'cleanup': 'Inbox cleanup'}.get(kind, kind)

    def publish(self, ident, kind, root, state, stage, done=None, total=None, message=''):
        return registry.publish('irl:' + ident, 'irl', self.title(kind, root), state, stage, done, total, message, guard=True)

    def close(self):
        self.stop.set(); self.wake.set(); self.thread.join(timeout=5)

    def submit(self, kind, root='', ids=None, mode='assisted', rules=None, batch_size=None, destinations=None, approval=None):
        if kind not in ('inventory', 'scan', 'classify', 'enrich', 'file', 'cleanup'):
            raise ValueError('Unknown job kind.')
        if kind in ('scan', 'inventory') and root not in self.catalogue.roots:
            raise ValueError('Unknown root.')
        scoped = kind == 'classify' and ids is None and root in self.catalogue.roots
        if kind not in ('scan', 'inventory') and not scoped and (not isinstance(ids, list) or not ids or (kind!='file' and len(ids) > 10000)):
            raise ValueError('Select between 1 and 10000 assets.')
        if approval is not None and (kind!='file' or not isinstance(approval,dict)
                or {e['id'] for e in approval['entries']}!=set(ids)):
            raise ValueError('Invalid prepared approval.')
        if kind == 'classify' and not scoped:
            from .batches import selection_state
            rows = selection_state(self.catalogue,ids)
            if (len(rows)!=len(set(ids)) or any(r['status'] not in ('indexed','unverified') or r['has_suggestion']
                                              or (root and r['root']!=root) for r in rows)):
                raise ValueError('Selection contains images already analysed or unavailable for analysis.')
        if destinations is not None and (kind != 'file' or not isinstance(destinations,dict)
                or set(destinations)!=set(ids or []) or any(not isinstance(v,str) for v in destinations.values())):
            raise ValueError('Filing destinations must match the selected images.')
        if batch_size is not None and (not isinstance(batch_size,int) or not 1 <= batch_size <= 1000000):
            raise ValueError('Invalid batch size.')
        if kind in ('classify','enrich') and self.classifier is None:
            raise ValueError('Local inference is unavailable.')
        if kind == 'enrich':
            if len(ids) != 1: raise ValueError('Select one image for enrichment.')
            item = self.catalogue.get(ids[0])
            if item['status']=='source_removed' or (item['root']=='inbox' and item['filing_links']):
                raise ValueError('Open the linked archive image for enrichment.')
        if kind == 'file' and not self.allow_writes:
            raise ValueError('Archive writes are disabled.')
        if kind == 'file' and (not self.allow_cleanup or not destinations):
            raise ValueError('Filing requires prepared destinations and verified source cleanup.')
        if kind == 'cleanup' and not self.allow_cleanup:
            raise ValueError('Inbox cleanup is disabled.')
        if mode not in ('analysis_only', 'assisted', 'autonomous', 'autonomous_file'):
            raise ValueError('Invalid processing mode.')
        if mode in ('autonomous','autonomous_file') and not self.allow_unattended:
            raise ValueError('Unattended processing is disabled.')
        if mode == 'autonomous_file' and (root == 'archive' or kind != 'classify'):
            raise ValueError('Unattended filing is disabled or the source is not the inbox.')
        if mode == 'autonomous_file' and not scoped:
            with self.catalogue.connect() as db:
                for ident in ids or []:
                    row = db.execute('SELECT root FROM assets WHERE id=?', (str(ident),)).fetchone()
                    if not row or row[0] != 'inbox': raise ValueError('Unattended filing accepts inbox assets only.')
        if mode == 'autonomous_file' and scoped and root != 'inbox':
            raise ValueError('Unattended filing accepts the inbox only.')
        if mode in ('autonomous','autonomous_file'):
            if kind != 'classify' or not isinstance(rules, dict) or rules.get('enabled') is not True:
                raise ValueError('Autonomous classification requires explicit rules.')
            if rules.get('version') != 1 or not isinstance(rules.get('categories'), list) or not rules['categories']:
                raise ValueError('Versioned allowed categories are required.')
            threshold = float(rules.get('threshold', 1))
            if not 0.9 <= threshold <= 1:
                raise ValueError('Autonomous threshold must be between 0.9 and 1.')
            if any(c not in self.catalogue.taxonomy()['subjects'] for c in rules['categories']):
                raise ValueError('Unknown allowed category.')
        ident = str(uuid.uuid4())
        request = {'root': root, 'ids': ids or [], 'mode': mode, 'rules': rules or {}}
        if destinations is not None: request['destinations'] = destinations
        if approval is not None: request['approval'] = approval
        with self.catalogue.connect() as db:
            if kind in ('classify','file','cleanup') and ids:
                db.execute('BEGIN IMMEDIATE')
                conflicts = ('classify',) if kind=='classify' else ('file','cleanup')
                for start in range(0,len(ids),500):
                    part=ids[start:start+500]
                    sql = ('SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id WHERE i.item IN ('+
                           ','.join('?' for _ in part)+') AND j.kind IN ('+','.join('?' for _ in conflicts)+
                           ") AND j.state IN ('queued','running','paused') AND i.state IN ('pending','running') LIMIT 1")
                    if db.execute(sql,[*part,*conflicts]).fetchone():
                        raise ValueError('A selected image is already being processed. Check Bulk jobs.')
            if kind == 'inventory':
                db.execute('BEGIN IMMEDIATE')
                for old in db.execute("SELECT id,request FROM jobs WHERE kind='inventory' AND state IN ('queued','running')"):
                    if json.loads(old['request']).get('root') == root:
                        return old['id']
            if kind == 'enrich':
                db.execute('BEGIN IMMEDIATE')
                old = db.execute("""SELECT j.id FROM jobs j JOIN job_items i ON i.job_id=j.id
                    WHERE j.kind='enrich' AND i.item=? AND j.state IN ('queued','running') LIMIT 1""", (ids[0],)).fetchone()
                if old: return old[0]
            db.execute('INSERT INTO jobs(id,kind,state,request,created,updated) VALUES(?,?,?,?,?,?)',
                       (ident, kind, 'queued', dump(request), stamp(), stamp()))
            if scoped:
                db.execute('''INSERT INTO job_items(job_id,item)
                  SELECT ?,a.id FROM assets a WHERE a.root=? AND a.status IN ('indexed','unverified')
                  AND NOT EXISTS(SELECT 1 FROM suggestions s WHERE s.asset_id=a.id)
                  AND NOT EXISTS(SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id
                    WHERE i.item=a.id AND j.kind='classify' AND j.state IN ('queued','running','paused'))
                  ORDER BY a.id LIMIT ?''', (ident,root,batch_size or -1))
            elif kind not in ('scan', 'inventory'):
                db.executemany('INSERT OR IGNORE INTO job_items(job_id,item) VALUES(?,?)', ((ident, str(i)) for i in ids))
        self.publish(ident, kind, root, 'queued', 'Queued')
        self.wake.set()
        return ident

    def list(self):
        with self.catalogue.connect() as db:
            rows = db.execute('''SELECT j.id,j.kind,j.state,j.created,j.updated,j.error,j.request,
             count(i.item) total, sum(CASE WHEN i.state='done' THEN 1 ELSE 0 END) done,
             sum(CASE WHEN i.state='error' THEN 1 ELSE 0 END) failed
             FROM jobs j LEFT JOIN job_items i ON i.job_id=j.id GROUP BY j.id
             ORDER BY CASE WHEN j.state='paused' THEN 0 ELSE 1 END,
                      CASE WHEN j.state='paused' THEN j.updated ELSE j.created END DESC LIMIT 100''')
            progress = {r['id'][4:]: r for r in registry.snapshot('irl')}
            result = []
            for row in rows:
                item = dict(row)
                item['root'] = json.loads(item.pop('request')).get('root', '')
                item['operation'] = progress.get(item['id'])
                item['title'] = self.title(item['kind'], item['root'])
                item['status_info'] = describe(item['state'],item['error'],
                    superseded=item['state']=='paused' and superseded(db,item['id'],item['kind']))
                if item['state']=='completed' and item['failed']:
                    item['status_info']['label']='Completed with errors'
                result.append(item)
            return result

    def action(self, ident, action):
        if action == 'retry':
            with self.catalogue.connect() as db:
                old = db.execute('SELECT state,kind FROM jobs WHERE id=?', (ident,)).fetchone()
                if old and old['kind']=='historical':
                    raise ValueError('Use the Historical Archive controls for this job.')
                if not old or old[0] != 'completed': raise ValueError('Only completed jobs can retry errors.')
                count = db.execute("UPDATE job_items SET state='pending',error='' WHERE job_id=? AND state='error'", (ident,)).rowcount
                if not count: raise ValueError('No failed items to retry.')
                db.execute("UPDATE jobs SET state='queued',error='',updated=? WHERE id=?", (stamp(), ident))
                job = db.execute('SELECT kind,request FROM jobs WHERE id=?', (ident,)).fetchone()
            self.publish(ident, job['kind'], json.loads(job['request']).get('root',''), 'queued', 'Queued')
            self.wake.set(); return
        state = {'pause': 'paused', 'resume': 'queued', 'cancel': 'cancelled'}.get(action)
        if not state:
            raise ValueError('Unknown job action.')
        with self.catalogue.connect() as db:
            old = db.execute('SELECT state,kind FROM jobs WHERE id=?', (ident,)).fetchone()
            if old and old['kind']=='historical':
                raise ValueError('Use the Historical Archive controls for this job.')
            if not old or old[0] not in ('queued', 'running', 'paused'):
                raise ValueError('Job cannot be changed in its current state.')
            if action == 'resume' and old[0] != 'paused':
                raise ValueError('Only paused jobs can be resumed.')
            if action == 'resume' and superseded(db,ident,old['kind']):
                raise ValueError('These images have already been processed. This job is superseded.')
            reason = 'Paused by operator.' if action == 'pause' else ''
            db.execute('UPDATE jobs SET state=?,error=?,updated=? WHERE id=?', (state, reason, stamp(), ident))
        with self.catalogue.connect() as db:
            job = db.execute('SELECT kind,request FROM jobs WHERE id=?', (ident,)).fetchone()
        root = json.loads(job['request']).get('root', '')
        self.publish(ident, job['kind'], root, {'paused':'warning','queued':'queued','cancelled':'cancelled'}[state],
                     {'paused':'Paused','queued':'Queued','cancelled':'Cancelled'}[state])
        self.wake.set()

    def detail(self, ident):
        with self.catalogue.connect() as db:
            job = db.execute('SELECT id,kind,state,error,created,updated FROM jobs WHERE id=?', (ident,)).fetchone()
            if not job: raise KeyError('Job not found.')
            errors = [dict(r) for r in db.execute("SELECT item,error FROM job_items WHERE job_id=? AND state='error' ORDER BY item LIMIT 100", (ident,))]
            data = dict(job)
            counts = dict(db.execute('SELECT state,count(*) FROM job_items WHERE job_id=? GROUP BY state', (ident,)))
            data['total'] = sum(counts.values())
            data['done'] = counts.get('done', 0) + counts.get('error', 0)
            data['failed'] = counts.get('error', 0)
            data['status_info'] = describe(data['state'],data['error'],
                superseded=data['state']=='paused' and superseded(db,ident,data['kind']))
            return {'job':data, 'errors':errors}

    def run(self):
        owner = None
        try:
            while not self.stop.is_set() and owner is None:
                try:
                    owner = WorkerLock(self.catalogue.data / 'worker.lock')
                except OSError:
                    self.stop.wait(1)
            if owner is None: return
            while not self.stop.is_set():
                try:
                    self.catalogue.ensure_historical_schema()
                    with stage('jobs.restart_recovery', 250), self.catalogue.connect() as db:
                        interrupted = [r[0] for r in db.execute(
                            "SELECT id FROM jobs WHERE state IN ('running','stopping')")]
                        for job_id in interrupted:
                            db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND state='running'", (job_id,))
                            db.execute("UPDATE historical_items SET state='pending' WHERE job_id=? AND state='processing'", (job_id,))
                        db.execute("""UPDATE historical_sessions SET ended=max(started,coalesce(
                          (SELECT cast(strftime('%s',updated) AS REAL) FROM jobs WHERE id=job_id),started))
                          WHERE ended IS NULL""")
                        db.execute("""UPDATE jobs SET state='paused',error='Interrupted; resume explicitly.'
                          WHERE kind='historical' AND state IN ('queued','running','stopping')""")
                        db.execute("UPDATE jobs SET state='paused',error='Interrupted; resume explicitly.' WHERE state='running'")
                    break
                except sqlite3.OperationalError as exc:
                    if not any(word in str(exc).lower() for word in ('locked', 'busy')): raise
                    self.stop.wait(1)
            if self.stop.is_set(): return
            # Restore durable queue state after a host restart without resuming work implicitly.
            with self.catalogue.connect() as db:
                rows = db.execute("SELECT id,kind,state,request,error FROM jobs WHERE state IN ('queued','paused')").fetchall()
            for row in rows:
                with self.catalogue.connect() as db:
                    if row['state']=='paused' and superseded(db,row['id'],row['kind']): continue
                root = json.loads(row['request']).get('root', '')
                interrupted = (row['error'] or '').startswith('Interrupted;')
                state = 'queued' if row['state']=='queued' else 'warning'
                self.publish(row['id'], row['kind'], root, state,
                             'Queued' if state=='queued' else 'Paused',
                             message=(row['error'] or 'Paused by operator.') if state=='warning' else '')
            self.ready.set()
            self._run_owned()
        finally:
            if owner: owner.close()

    def _run_owned(self):
        while not self.stop.is_set():
            self.wake.wait(1); self.wake.clear()
            if self.stop.is_set(): break
            with self.catalogue.connect() as db:
                restriction = " AND kind IN ('scan','inventory')" if self.maintenance else ''
                job = db.execute("SELECT * FROM jobs WHERE state='queued'" + restriction +
                    " ORDER BY CASE kind WHEN 'scan' THEN 2 WHEN 'inventory' THEN 1 ELSE 0 END,created LIMIT 1").fetchone()
                if job:
                    claimed = db.execute("UPDATE jobs SET state='running',updated=? WHERE id=? AND state='queued'",
                                         (stamp(), job['id'])).rowcount
                    if not claimed: job = None
            if not job: continue
            root = json.loads(job['request']).get('root', '')
            self.publish(job['id'], job['kind'], root, 'working', 'Starting')
            try:
                self.process(dict(job))
                with self.catalogue.connect() as db:
                    final = db.execute('SELECT state FROM jobs WHERE id=?', (job['id'],)).fetchone()[0]
                if final == 'completed':
                    with self.catalogue.connect() as db:
                        total, done, failed = db.execute("SELECT count(*),coalesce(sum(state='done'),0),coalesce(sum(state='error'),0) FROM job_items WHERE job_id=?", (job['id'],)).fetchone()
                    self.publish(job['id'], job['kind'], root, 'warning' if failed else 'success',
                                 'Complete with errors' if failed else 'Complete',
                                 done, total,
                                 message=f'{failed} items failed' if failed else '')
                    if job['kind']=='classify':
                        with self.catalogue.connect() as db:
                            for old in db.execute("SELECT id FROM jobs WHERE kind='classify' AND state='paused'"):
                                if superseded(db,old['id'],'classify'): registry.forget('irl:'+old['id'])
                elif final == 'paused' and job['kind']=='historical':
                    self.publish(job['id'], job['kind'], root, 'warning', 'Paused at transaction boundary')
            except Exception as exc:
                with self.catalogue.connect() as db:
                    changed = db.execute("UPDATE jobs SET state='paused',error=?,updated=? WHERE id=? AND state='running'",
                               (str(exc)[:1000], stamp(), job['id'])).rowcount
                    db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND state='running'", (job['id'],))
                if changed:
                    status = describe('paused',str(exc))
                    resource = status['label']=='Waiting for resources or calibration'
                    self.publish(job['id'], job['kind'], root, 'warning' if resource else 'error',
                                 'System-paused for resources' if resource else 'Paused after failure', message=str(exc))
            self.wake.set()

    def active(self, ident):
        with self.catalogue.connect() as db:
            row = db.execute('SELECT state FROM jobs WHERE id=?', (ident,)).fetchone()
            return not self.stop.is_set() and row and row[0] == 'running'

    def process(self, job):
        ident, kind, request = job['id'], job['kind'], json.loads(job['request'])
        if kind == 'historical':
            from .historical import process
            process(self, ident)
            return
        if kind=='file' and request.get('approval'):
            from .batches import approve
            from .filing_policy import validate_filename
            from pathlib import PurePosixPath
            approval = request['approval']
            for entry in approval['entries']:
                relative = entry['destination']
                if not isinstance(relative,str) or '\\' in relative:
                    raise ValueError('A validated destination is required.')
                validate_filename(PurePosixPath(relative).name)
                self.catalogue.path('archive',relative)
            approve(self.catalogue,approval['batch'],approval['entries'],
                    filing_job=ident,job_request=request)
            request.pop('approval')
        if kind == 'inventory':
            count = 0
            last = 0
            root = request['root']
            self.publish(ident, kind, root, 'working', 'Discovering images', 0)
            batch = []
            def commit(entries):
                with self.catalogue.connect() as db:
                    self.catalogue.inventory_batch(db, request['root'], entries)
                    db.executemany("INSERT OR REPLACE INTO job_items(job_id,item,state) VALUES(?,?,'done')",
                                   ((ident, relative) for relative, _ in entries))
            for entry in self.catalogue.discover_entries(request['root']):
                count += 1
                if time.monotonic() - last >= .5:
                    self.publish(ident, kind, root, 'working', 'Discovering images', count)
                    last = time.monotonic()
                batch.append(entry)
                if len(batch) >= 500:
                    if not self.active(ident): return
                    commit(batch); batch.clear()
            if batch and self.active(ident): commit(batch)
            if not self.active(ident): return
            self.publish(ident, kind, root, 'working', 'Updating catalogue', count, count)
            with self.catalogue.connect() as db:
                db.execute("UPDATE jobs SET state='completed',updated=? WHERE id=? AND state='running'", (stamp(), ident))
            return
        if kind == 'scan' and not request.get('discovered'):
            batch = []
            for relative in self.catalogue.discover(request['root']):
                batch.append((ident, relative))
                if len(batch) >= 500:
                    if not self.active(ident): return
                    with self.catalogue.connect() as db:
                        db.executemany('INSERT OR IGNORE INTO job_items(job_id,item) VALUES(?,?)', batch)
                    batch.clear()
            if batch:
                with self.catalogue.connect() as db:
                    db.executemany('INSERT OR IGNORE INTO job_items(job_id,item) VALUES(?,?)', batch)
            request['discovered'] = True
            with self.catalogue.connect() as db:
                db.execute('UPDATE jobs SET request=? WHERE id=?', (dump(request), ident))
        if kind == 'scan':
            self.process_scan(ident, request['root'])
            return
        with self.catalogue.connect() as db:
            done, total = db.execute("SELECT sum(state='done'),count(*) FROM job_items WHERE job_id=?", (ident,)).fetchone()
        done = done or 0
        while self.active(ident):
            with self.catalogue.connect() as db:
                row = db.execute("SELECT item FROM job_items WHERE job_id=? AND state='pending' ORDER BY item LIMIT 1", (ident,)).fetchone()
                if row:
                    db.execute("UPDATE job_items SET state='running' WHERE job_id=? AND item=?", (ident, row[0]))
            if not row: break
            item = row[0]
            stage = {'classify':'AI analysis and classification','file':'Filing and indexing','cleanup':'Checking recovery copies'}.get(kind, kind)
            self.publish(ident, kind, request.get('root',''), 'working', stage, done or 0, total)
            try:
                if kind == 'scan':
                    self.catalogue.index(request['root'], item)
                elif kind == 'file':
                    file_asset(self.catalogue, item, self.allow_writes, request.get('destinations',{}).get(item),self.allow_cleanup)
                elif kind == 'cleanup':
                    cleanup_inbox(self.catalogue, item, self.allow_cleanup)
                elif kind == 'enrich':
                    from .semantic import snapshot
                    existing = self.catalogue.get(item)
                    baseline = snapshot(existing)
                    with reporting(lambda state, stage, message: self.publish(ident, kind, '', state, stage, done, total, message)):
                        self.publish(ident, kind, '', 'working', 'Verifying image contents', done, total)
                        path = self.catalogue.content(item)
                        self.publish(ident, kind, '', 'working', 'Extracting source metadata', done, total)
                        evidence = self.catalogue.inspect_provenance(item)['source']
                        result, model = self.classifier(path, context={
                            'title':existing['title'], 'category':existing['category'],
                            'asset_type':existing.get('details',{}).get('asset_type','image')})
                        from .source_metadata import with_origin_evidence
                        result = with_origin_evidence(result, evidence)
                    if not self.active(ident):
                        with self.catalogue.connect() as db:
                            db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND item=?", (ident,item))
                        return
                    self.catalogue.save_enrichment(item, result, model, baseline)
                else:
                    existing = self.catalogue.get(item)
                    if existing['status'] in ('reviewed','source_removed') or existing['suggestion']:
                        with self.catalogue.connect() as db:
                            db.execute("UPDATE job_items SET state='done' WHERE job_id=? AND item=?", (ident,item))
                        done += 1
                        continue
                    with reporting(lambda state, stage, message: self.publish(ident, kind, '', state, stage, done or 0, total, message)):
                        self.publish(ident, kind, '', 'working', 'Verifying image contents', done, total)
                        try:
                            path = self.catalogue.content(item)
                        except (ValueError, OSError, KeyError) as exc:
                            self.catalogue.exception(item, 'Source verification failed: ' + str(exc))
                            with self.catalogue.connect() as db:
                                db.execute("UPDATE job_items SET state='error',error=? WHERE job_id=? AND item=?",
                                           (str(exc)[:1000],ident,item))
                            done += 1
                            continue
                        self.publish(ident, kind, '', 'working', 'AI analysis and classification', done, total)
                        evidence = self.catalogue.inspect_provenance(item)['source']
                        result, model = self.classifier(path)
                        from .source_metadata import with_origin_evidence
                        result = with_origin_evidence(result, evidence)
                    if not self.active(ident):
                        with self.catalogue.connect() as db:
                            db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND item=?", (ident, item))
                        return
                    if not isinstance(result, dict): raise ValueError('Invalid classifier response.')
                    with self.catalogue.connect() as db:
                        db.execute('INSERT OR REPLACE INTO suggestions VALUES(?,?,?,?)', (item, dump(result), model, stamp()))
                        self.catalogue.store_enrichment(db,item,result,model,existing)
                        db.execute("UPDATE assets SET status=? WHERE id=? AND status IN ('indexed','unverified')",
                                   ('analysed' if request['mode']=='analysis_only' else 'needs_review', item))
                        self.catalogue.event(db, 'suggested', item, {'model': model, 'job': ident})
                    if (request['mode'] in ('autonomous','autonomous_file')
                            and result.get('category') in request['rules']['categories']
                            and float(result.get('confidence', 0)) >= float(request['rules']['threshold'])):
                        category = result.get('category', '')
                        if result.get('subcategory'): category += '/' + str(result['subcategory'])[:80].replace('/', '-')
                        from .semantic import assess_title, quality
                        title = existing['title']
                        if assess_title(title) != 'meaningful': title = result.get('short_name') or title
                        candidate = dict(existing, title=title, category=category, description=result.get('description',''), suggestion=result)
                        issues = quality(candidate, self.catalogue.data)
                        if issues:
                            self.catalogue.exception(item, 'Semantic review required: ' + '; '.join(issues))
                            with self.catalogue.connect() as db:
                                db.execute("UPDATE job_items SET state='done' WHERE job_id=? AND item=?", (ident,item))
                            done += 1
                            continue
                        self.catalogue.review(item, {'title':title,'category': category, 'description': result.get('description', ''),
                                                     'tags': result.get('tags', []), 'status': 'reviewed'})
                        if request['mode'] == 'autonomous_file':
                            try:
                                file_asset(self.catalogue, item, self.allow_writes,allow_cleanup=self.allow_cleanup)
                            except (ValueError, OSError) as exc:
                                self.catalogue.exception(item, 'Filing requires attention: ' + str(exc))
                    elif request['mode'] in ('autonomous','autonomous_file'):
                        self.catalogue.exception(item, 'Classification requires review under the configured rules.')
                state, error = 'done', ''
            except (ValueError, OSError, KeyError) as exc:
                if kind in ('classify','enrich'):
                    if kind == 'enrich':
                        raise RuntimeError('Enrichment paused: ' + str(exc)) from exc
                    self.catalogue.exception(item, 'Analysis requires attention: ' + str(exc))
                    with self.catalogue.connect() as db:
                        db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND item=?", (ident, item))
                    raise RuntimeError('Inference paused: ' + str(exc)) from exc
                if kind in ('file','cleanup'):
                    try:
                        self.catalogue.get(item)
                        self.catalogue.exception(item, 'Filing requires attention: ' + str(exc))
                    except KeyError:
                        pass
                state, error = 'error', str(exc)[:1000]
            except Exception:
                with self.catalogue.connect() as db:
                    db.execute("UPDATE job_items SET state='pending' WHERE job_id=? AND item=?", (ident, item))
                raise
            with self.catalogue.connect() as db:
                db.execute('UPDATE job_items SET state=?,error=? WHERE job_id=? AND item=?', (state, error, ident, item))
            done += 1
        with self.catalogue.connect() as db:
            db.execute("UPDATE jobs SET state='completed',updated=? WHERE id=? AND state='running'", (stamp(), ident))

    def process_scan(self, ident, root):
        with self.catalogue.connect() as db:
            total = db.execute('SELECT count(*) FROM job_items WHERE job_id=?', (ident,)).fetchone()[0]
        # Bounded parallel reads hide SMB latency without using GPU resources.
        workers = max(1, min(8, int(os.environ.get('ARIADNE_IRL_SCAN_WORKERS', '4'))))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while self.active(ident):
                with self.catalogue.connect() as db:
                    if db.execute("SELECT 1 FROM jobs WHERE state='queued' AND kind<>'scan' LIMIT 1").fetchone():
                        db.execute("UPDATE jobs SET state='queued',updated=? WHERE id=? AND state='running'", (stamp(), ident))
                        if self.maintenance: self.stop.set()
                        return
                    rows = db.execute("SELECT item FROM job_items WHERE job_id=? AND state='pending' ORDER BY item LIMIT ?", (ident,workers * 4)).fetchall()
                    db.executemany("UPDATE job_items SET state='running' WHERE job_id=? AND item=?", ((ident,r[0]) for r in rows))
                    keys = [r[0].replace('\\', '/').casefold() for r in rows]
                    old = {}
                    if keys:
                        sql = 'SELECT * FROM assets WHERE root=? AND path_key IN (' + ','.join('?' for _ in keys) + ')'
                        old = {r['path_key']:r for r in db.execute(sql, [root, *keys])}
                if not rows: break
                with self.catalogue.connect() as db:
                    done = db.execute("SELECT count(*) FROM job_items WHERE job_id=? AND state IN ('done','error')", (ident,)).fetchone()[0]
                self.publish(ident, 'scan', root, 'working', 'Verifying image contents', done, total)
                futures = {pool.submit(self.catalogue.prepare_index, root, r[0], old.get(k)):r[0] for r,k in zip(rows,keys)}
                results, prepared = [], []
                for future in as_completed(futures):
                    item = futures[future]
                    try:
                        prepared.append(future.result()); results.append(('done', '', ident, item))
                    except (OSError, ValueError, KeyError, Image.DecompressionBombError) as exc:
                        results.append(('error', str(exc)[:1000], ident, item))
                with self.catalogue.connect() as db:
                    for item in prepared: self.catalogue.store_index(db, item)
                    db.executemany('UPDATE job_items SET state=?,error=? WHERE job_id=? AND item=?', results)
        with self.catalogue.connect() as db:
            db.execute("UPDATE jobs SET state='completed',updated=? WHERE id=? AND state='running'", (stamp(), ident))
