import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from irl.catalogue import Catalogue, digest
from irl.jobs import Jobs
from irl import historical as h


def result(confidence=.99):
    return dict(short_name='Mountain lake at sunrise', description='A mountain lake reflecting the sunrise.',
                category='nature', subcategory='lake', tags=['lake','mountains'],
                asset_type='photograph', origin='unknown', confidence=confidence, uncertainty='')


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / 'archive'; self.root.mkdir()
        self.cat = Catalogue(self.base / 'data', {'archive':self.root, 'inbox':self.base/'inbox'})
        self.jobs = None
        h.invalidate(self.cat)

    def tearDown(self):
        if self.jobs: self.jobs.close()
        self.tmp.cleanup()

    def image(self, name, color='red'):
        p = self.root/name; p.parent.mkdir(parents=True,exist_ok=True)
        Image.new('RGB',(32,24),color).save(p)
        return p

    def worker(self, classifier=lambda p:(result(),'test-model')):
        self.jobs = Jobs(self.cat,classifier,allow_writes=True)
        return self.jobs

    def scan(self):
        for _ in range(200):
            d = h.inventory(self.cat)
            if not d.get('scanning') and not d.get('inventory_pending'): return d
            time.sleep(.01)
        self.fail('Discovery timed out')

    def wait_state(self, job, states=('completed',)):
        for _ in range(500):
            with self.cat.connect() as db:
                state = db.execute('SELECT state FROM jobs WHERE id=?',(job,)).fetchone()[0]
            if state in states: return state
            time.sleep(.01)
        self.fail('Job timed out')

    def test_review_recovery_files_failures_and_exceptions_without_inference(self):
        from irl.catalogue import dump, stamp
        images = []
        for name, state in [('failure.jpg','failure'), ('exception.jpg','exception')]:
            path = self.image(name)
            ident = self.cat.index('archive', name)
            self.cat.review(ident, {'title':'Mountain lake','description':'A mountain lake at sunrise.',
                                    'category':'nature','tags':['lake'],'status':'reviewed'})
            images.append((path,ident,state,digest(path)))
        full = '45a48c16-424a-485e-9955-bb7945708cec'
        with self.cat.connect() as db:
            db.execute('INSERT INTO jobs(id,kind,state,request,created,updated,error) VALUES(?,?,?,?,?,?,?)',
                       (full,'historical','paused',dump({'full':True}),stamp(),stamp(),'Stopped'))
            for path,ident,state,sha in images:
                db.execute("INSERT INTO historical_items(path_key,source,state,error,job_id,updated) VALUES(?,?,?,?,?,?)",
                           (path.name,path.name,state,'Original failure',full,stamp()))
                db.execute("INSERT INTO job_items(job_id,item,state,error) VALUES(?,?,'error','Original failure')",
                           (full,path.name))
        self.scan()
        def unexpected(path): raise AssertionError('Approved metadata should be reused')
        worker = self.worker(unexpected)
        for path,ident,state,sha in images:
            from irl import webapi
            with patch.object(webapi,'instance',return_value=(self.cat,worker)):
                status,_,asset = webapi._dispatch('GET','/irl/api/v1/assets/'+ident)
                self.assertEqual(status,200)
                self.assertEqual(asset['historical_recovery']['state'],state)
                route = '/irl/api/v1/assets/'+ident+'/historical-recover'
                with self.assertRaises(ValueError): webapi._dispatch('POST',route,{})
                with patch('irl.historical.discovery', side_effect=AssertionError('Full discovery is unnecessary')):
                    status,_,response = webapi._dispatch('POST',route,{'confirmed':True})
                self.assertEqual(status,200)
                job = response['job']
            self.wait_state(job)
            self.assertFalse(path.exists())
            with self.cat.connect() as db:
                item = db.execute('SELECT state,destination FROM historical_items WHERE path_key=?',(path.name,)).fetchone()
                self.assertEqual(item['state'],'filed')
                self.assertEqual(digest(self.root/item['destination']),sha)
                destination = self.root / item['destination']
                recorded = self.cat.get(ident)
                self.assertEqual(recorded['mtime_ns'],destination.stat().st_mtime_ns)
                self.assertEqual(self.cat.original(ident)[1],destination.read_bytes())
                self.assertEqual(db.execute('SELECT state FROM job_items WHERE job_id=? AND item=?',
                                            (full,path.name)).fetchone()[0],'done')
                self.assertTrue(db.execute("SELECT 1 FROM events WHERE action='historical_checkpoint_reconciled' AND asset_id=?",(ident,)).fetchone())
            self.assertIsNone(h.recovery_for_asset(worker,ident))
        with self.cat.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM jobs WHERE id=?',(full,)).fetchone()[0],'paused')

    def test_historical_review_guides_missing_fields_and_accepts_saved_ai_after_empty_review(self):
        from irl import webapi
        from irl.catalogue import stamp
        path = self.image('2011-01-26-cable-car-station-3.jpg')
        ident = self.cat.index('archive',path.name)
        other = self.image('2011-02-01-other-scene.jpg')
        other_id = self.cat.index('archive',other.name)
        with self.cat.connect() as db:
            for p, a in [(path,ident),(other,other_id)]:
                db.execute("INSERT INTO historical_items(path_key,source,asset_id,state,error,updated) VALUES(?,?,?,'failure','old failure',?)",
                           (p.name,p.name,a,stamp()))
            eid = self.cat.store_enrichment(db,ident,{
                'short_name':'Cable Car Station','description':'A cable car station surrounded by trees.',
                'category':'places','subcategory':'transportation hub','tags':['cable car'],
                'asset_type':'image','origin':'photograph'},'test',self.cat.get(ident))
        # Simulate a legacy empty approval that materialized form defaults.
        self.cat.review(ident, {'title':path.stem,'category':'','description':'','tags':[],
                                'details':{'asset_type':'image','origin':'unknown'}})
        worker = self.worker()
        with patch.object(webapi,'instance',return_value=(self.cat,worker)):
            route = '/irl/api/v1/assets/'+ident
            _,_,asset = webapi._dispatch('GET',route)
            self.assertTrue(asset['title_is_placeholder'])
            self.assertEqual({i['field'] for i in asset['historical_recovery']['issues']},
                             {'category','description'})
            with self.assertRaises(ValueError):
                webapi._dispatch('POST',route+'/review',{'title':path.stem,'category':'','description':''})
            _,_,check = webapi._dispatch('POST',route+'/historical-review-check',
                                         {'title':path.stem,'category':'places','description':'A cable car station in a park.'})
            self.assertEqual(check['issues'],[])
            fields = list(asset['enrichment']['payload']['values'])
            _,_,updated = webapi._dispatch('POST',route+'/enrichment/accept',{'id':eid,'fields':fields})
            self.assertEqual(updated['title'],'Cable Car Station')
            self.assertEqual(updated['category'],'places/transportation hub')
            _,_,asset = webapi._dispatch('GET',route)
            self.assertEqual(asset['historical_recovery']['issues'],[])
            _,_,nxt = webapi._dispatch('GET','/irl/api/v1/historical/next?after='+path.name)
            self.assertEqual(nxt['next']['id'],other_id)

    def test_suggestion_acceptance_rejects_real_concurrent_edits(self):
        from irl.catalogue import stamp
        p = self.image('a.jpg'); ident = self.cat.index('archive',p.name)
        with self.cat.connect() as db:
            eid = self.cat.store_enrichment(db,ident,result(),'test',self.cat.get(ident))
        self.cat.review(ident, {'title':'Operator title','description':'An operator written description.',
                                 'category':'nature','tags':['operator']})
        with self.assertRaises(ValueError):
            self.cat.accept_enrichment(ident,eid,['description'])

    def test_individual_recovery_routes_filename_collision_without_overwrite(self):
        from irl.catalogue import stamp
        name = '2011-11-05-flooded-residential-area-2.jpg'
        source = self.image(name,'red')
        existing = self.image('Photographs/2011/'+name,'blue')
        dated = self.image('Photographs/2011/2011-11-05/'+name,'green')
        original_hash, existing_hash, dated_hash = map(digest,(source,existing,dated))
        ident = self.cat.index('archive',name)
        self.cat.index('archive',existing.relative_to(self.root).as_posix())
        self.cat.index('archive',dated.relative_to(self.root).as_posix())
        self.cat.review(ident, {'title':'Flooded Residential Area',
            'description':'Floodwater surrounds houses and metal gates.',
            'category':'places/urban flooding','tags':['flood'],
            'details':{'asset_type':'photograph'}})
        with self.cat.connect() as db:
            db.execute("INSERT INTO historical_items(path_key,source,asset_id,state,error,updated) VALUES(?,?,?,'exception','Destination filename conflict',?)",
                       (name,name,ident,stamp()))
        worker = self.worker(lambda p: self.fail('No inference is needed'))
        job = h.recover_asset(worker,ident,confirmed=True)['job']
        self.wait_state(job)
        self.assertFalse(source.exists())
        self.assertEqual(digest(existing),existing_hash)
        self.assertEqual(digest(dated),dated_hash)
        item = self.cat.get(ident)
        self.assertEqual(item['path'],f'Photographs/2011/2011-11-05/{original_hash[:12]}/{name}')
        self.assertEqual(digest(self.root/item['path']),original_hash)
        with self.cat.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM historical_items WHERE path_key=?',(name,)).fetchone()[0],'filed')
            self.assertTrue(db.execute("SELECT 1 FROM events WHERE asset_id=? AND action='historical_destination_disambiguated'",(ident,)).fetchone())

    def test_scope_authorisation_and_verified_filing(self):
        p = self.image('IMG_001.jpg'); sha = digest(p)
        nested = self.image('old/leave.jpg')
        ident = self.cat.index('archive',p.name)
        self.assertEqual(self.scan()['counts']['remaining'],1)
        j = self.worker()
        with self.assertRaises(ValueError): h.start(j)
        with self.assertRaises(ValueError): h.start(j,confirmed=False,full=True)
        job = h.start(j,confirmed=True,limit=1)['job']
        self.wait_state(job)
        item = self.cat.get(ident)
        self.assertFalse(p.exists()); self.assertTrue(nested.exists())
        dest = self.cat.path('archive',item['path'])
        self.assertEqual(dest.name,p.name); self.assertEqual(digest(dest),sha)
        self.assertEqual(item['category'],'nature/lake')
        self.assertEqual(item['details']['field_provenance']['category']['authority'],'historical_policy')
        self.assertEqual(self.scan()['counts']['filed'],1)
        h.accept(self.cat,job,confirmed=True)
        with self.assertRaises(ValueError): j.submit('classify',root='archive',mode='autonomous_file')

    def test_full_start_requires_authorisation_without_subset_acceptance(self):
        self.image('a.jpg')
        self.scan()
        j = self.worker()
        j.maintenance = True  # Hold the isolated job before it can execute.
        job = h.start(j, confirmed=True, full=True)['job']
        h.action(j, job, 'stop', confirmed=True)
        self.wait_state(job, ('paused',))
        self.assertTrue((self.root/'a.jpg').exists())

    def test_refresh_keeps_last_discovery_available(self):
        self.image('a.jpg'); self.scan()
        with patch('irl.historical.threading.Thread') as thread:
            refreshed=h.discovery(self.cat,refresh=True)
            self.assertEqual(refreshed['names'],['a.jpg'])
            self.assertTrue(refreshed['refreshing'])
            h.forget_source(self.cat,'a.jpg')
            self.assertEqual(h.discovery(self.cat)['names'],[])
            self.assertEqual(thread.call_count,1)

    def test_filed_source_is_hidden_until_discovery_confirms_reappearance(self):
        p = self.image('a.jpg')
        self.cat.index('archive', p.name)
        with self.cat.connect() as db:
            db.execute("INSERT INTO historical_items(path_key,source,state,updated) VALUES(?,?,'filed',?)",
                       (p.name, p.name, h.stamp()))
        self.assertEqual(h.reappeared_names(self.cat), [])
        self.assertEqual(self.cat.search(root='archive', historical=True)['total'], 0)
        self.scan()
        names = h.reappeared_names(self.cat)
        self.assertEqual(names, ['a.jpg'])
        result = self.cat.search(root='archive', historical=True, historical_state='exception',
                                 historical_reappeared=names)
        self.assertEqual(result['items'][0]['historical_state'], 'reappeared')

    def test_root_gallery_discovery_does_not_wait_for_metadata_indexing(self):
        self.image('a.jpg'); released=threading.Event()
        def hold_index(cat, entries): released.wait(3)
        with patch('irl.historical._inventory_missing',side_effect=hold_index):
            h._scan(self.cat)
            d=h.discovery(self.cat)
            self.assertEqual(d['names'],['a.jpg'])
            self.assertTrue(d['inventory_pending'])
            self.assertEqual(h.inventory(self.cat)['items'][0]['name'],'a.jpg')
            released.set()

    def test_filing_during_initial_scan_does_not_reappear_in_cache(self):
        self.image('a.jpg')
        h._cache[str(self.root)]={'scanning':True}
        h.forget_source(self.cat,'a.jpg')
        with patch('irl.historical._inventory_missing'):
            h._scan(self.cat)
        self.assertEqual(h.discovery(self.cat)['names'],[])

    def test_conflict_and_low_confidence_continue(self):
        self.image('a.jpg'); self.image('b.jpg'); self.image('c.jpg')
        conflict = self.image('Photographs/2026/a.jpg','blue')
        # Route uses the source date, so force a deterministic date in the catalogue.
        for name in ('a.jpg','b.jpg','c.jpg'):
            ident = self.cat.index('archive',name)
            with self.cat.connect() as db:
                db.execute("UPDATE assets SET image_date='2026-01-01T00:00:00+00:00',date_source='filename',metadata='{}' WHERE id=?",(ident,))
        original = digest(conflict)
        def classify(p):
            if p.name=='b.jpg': return result(.4),'test'
            if p.name=='c.jpg': raise OSError('Unreadable image')
            return result(),'test'
        self.scan(); j=self.worker(classify)
        job=h.start(j,confirmed=True,limit=3)['job']; self.wait_state(job)
        c=self.scan()['counts']
        self.assertEqual((c['exceptions'],c['failures'],c['filed']),(1,1,1))
        self.assertEqual(digest(conflict),original)
        self.assertTrue((self.root/'a.jpg').exists())

    def test_stop_resume_and_restart(self):
        self.image('a.jpg'); self.image('b.jpg')
        entered, release = threading.Event(), threading.Event()
        def classify(p):
            if p.name=='a.jpg':
                entered.set(); release.wait(5)
            return result(),'test'
        self.scan(); j=self.worker(classify)
        job=h.start(j,confirmed=True,limit=2)['job']
        self.assertTrue(entered.wait(5))
        h.action(j,job,'stop',confirmed=True); release.set()
        self.wait_state(job,('paused',))
        self.assertFalse((self.root/'a.jpg').exists()); self.assertTrue((self.root/'b.jpg').exists())
        j.close(); self.jobs=None
        # Simulate a crash after claiming the next item.
        with self.cat.connect() as db:
            db.execute("UPDATE jobs SET state='running' WHERE id=?",(job,))
            db.execute("UPDATE job_items SET state='running' WHERE job_id=? AND item='b.jpg'",(job,))
            db.execute("UPDATE historical_items SET state='processing' WHERE source='b.jpg'")
        j=self.worker()
        self.wait_state(job,('paused',))
        h.action(j,job,'resume',confirmed=True); self.wait_state(job)
        self.assertEqual(self.scan()['counts']['filed'],2)

    def test_recovery_after_publication_and_catalogue_update(self):
        p=self.image('old.jpg'); sha=digest(p); ident=self.cat.index('archive',p.name)
        self.scan(); j=self.worker()
        with patch('irl.historical.remove_verified',side_effect=OSError('interrupted')):
            job=h.start(j,confirmed=True,limit=1)['job']; self.wait_state(job,('paused',))
        self.assertTrue(p.exists())
        with self.cat.connect() as db:
            self.assertNotEqual(db.execute('SELECT state FROM historical_moves').fetchone()[0],'cleaned')
        h.action(j,job,'resume',confirmed=True); self.wait_state(job)
        self.assertFalse(p.exists())
        self.assertEqual(digest(self.cat.path('archive',self.cat.get(ident)['path'])),sha)
        self.assertEqual(self.scan()['counts']['filed'],1)

    def test_subject_evidence_and_saved_exception_recovery(self):
        p=self.image('puppy.jpg'); ident=self.cat.index('archive',p.name)
        saved=dict(short_name='Puppy on couch', description='A puppy rests on a couch.',
                   category='other',subcategory='pet',tags=['puppy','couch'],confidence=.7,
                   uncertainty='The origin cannot be confirmed.',
                   alternatives=[{'category':'food','confidence':.2}])
        from irl.catalogue import dump,stamp
        with self.cat.connect() as db:
            db.execute('INSERT INTO suggestions VALUES(?,?,?,?)',(ident,dump(saved),'saved',stamp()))
            db.execute("INSERT INTO historical_items(path_key,source,asset_id,state,error,updated) VALUES(?,?,?,'exception','old',?)",
                       (p.name,p.name,ident,stamp()))
        self.scan()
        j=self.worker(lambda p: (_ for _ in ()).throw(AssertionError('Unexpected inference')))
        job=h.start(j,confirmed=True,recover=True,names=[p.name])['job']; self.wait_state(job)
        self.assertFalse(p.exists())
        self.assertEqual(self.cat.get(ident)['category'],'other/pet')
        self.assertEqual(self.cat.get(ident)['suggestion'],saved)
        from irl.batches import assess_classification
        item=dict(self.cat.get(ident), status='needs_review')
        people=dict(short_name='People with trophy', description='Two individuals hold a trophy.',
                    category='people',tags=['trophy','smiling'],confidence=.7,
                    uncertainty='The exact event is not identifiable.')
        item.update(title='IMG_001',description='',category='',tags=[],details={})
        fields,blocking,concerns=assess_classification(item,people,self.cat.data,('people',))
        self.assertEqual(fields['category'],'people')
        self.assertFalse(blocking)
        self.assertTrue(concerns)

    def test_stop_is_idempotent_and_full_resume_uses_checkpoint(self):
        self.image('a.jpg'); self.image('b.jpg'); self.scan()
        entered, release=threading.Event(),threading.Event()
        def classify(p):
            entered.set(); release.wait(5); return result(),'test'
        j=self.worker(classify)
        job=h.start(j,confirmed=True,full=True)['job']
        self.assertTrue(entered.wait(5))
        self.assertEqual(h.action(j,job,'stop',confirmed=True)['state'],'stopping')
        self.assertEqual(h.action(j,job,'stop',confirmed=True)['state'],'stopping')
        release.set(); self.wait_state(job,('paused',))
        self.assertEqual(h.action(j,job,'stop',confirmed=True)['state'],'paused')
        # A pre-fix full job has no recovery acceptance marker.
        from irl.catalogue import dump
        with self.cat.connect() as db:
            db.execute('UPDATE jobs SET request=? WHERE id=?',(dump({'root':'archive','full':True}),job))
        with self.cat.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM job_items WHERE job_id=? AND state='running'",(job,)).fetchone()[0],0)
        h.action(j,job,'resume',confirmed=True)
        self.wait_state(job)

    def test_saved_analysis_reused_and_failure_does_not_block(self):
        p=self.image('a.jpg'); self.image('b.jpg')
        ident=self.cat.index('archive',p.name)
        from irl.catalogue import dump, stamp
        with self.cat.connect() as db:
            db.execute('INSERT INTO suggestions VALUES(?,?,?,?)',(ident,dump(result()),'old',stamp()))
        calls=[]
        def classify(p):
            calls.append(p.name)
            return result(),'new'
        self.scan(); j=self.worker(classify)
        job=h.start(j,confirmed=True,limit=2)['job']; self.wait_state(job)
        self.assertEqual(calls,['b.jpg'])
        self.assertEqual(self.scan()['counts']['filed'],2)

    def test_bulk_recovery_repairs_only_missing_description(self):
        from irl.catalogue import dump,stamp
        for name in ('a.jpg','b.jpg'):
            self.image(name)
            ident=self.cat.index('archive',name)
            saved=dict(result(), description='') if name=='b.jpg' else result(.7)
            with self.cat.connect() as db:
                db.execute('INSERT INTO suggestions VALUES(?,?,?,?)',(ident,dump(saved),'saved',stamp()))
                db.execute("""INSERT INTO historical_items(path_key,source,asset_id,state,error,updated)
                  VALUES(?,?,?,'exception','old reason',?)""",(name,name,ident,stamp()))
        self.scan(); calls=[]
        def classify(path, **options):
            calls.append(path.name)
            self.assertTrue(options.get('description_only'))
            return result(),'repair'
        j=self.worker(classify)
        job=h.start(j,confirmed=True,recover=True,recover_all=True)['job']
        self.wait_state(job)
        self.assertEqual(calls,['b.jpg'])
        self.assertEqual(self.scan()['counts']['filed'],2)

    def test_description_repair_uses_required_schema_and_host_lease(self):
        import io, json, sys
        from contextlib import nullcontext
        from types import SimpleNamespace
        from irl.ariadne_ai import classify
        path=self.image('a.jpg'); requests=[]; leases=[]
        def lease(model, endpoint, **options):
            leases.append((model,options)); return nullcontext()
        def respond(request, **options):
            requests.append(json.loads(request.data))
            return io.BytesIO(json.dumps({'response':json.dumps({'description':'A red image.'})}).encode())
        runtime=SimpleNamespace(DEFAULT_ENDPOINT='http://localhost', inference_lease=lease)
        with patch.dict(sys.modules,{'ollama_runtime':runtime}), patch('irl.ariadne_ai.urlopen',side_effect=respond):
            output, model=classify(path,description_only=True)
        self.assertEqual(output['description'],'A red image.')
        self.assertEqual(requests[0]['format']['required'],['description'])
        self.assertEqual(requests[0]['options'],{'temperature':0,'num_ctx':4096})
        self.assertFalse(leases[0][1]['allow_calibration'])

    def test_recovery_keeps_unresolved_exception_visible_until_filed(self):
        from irl.catalogue import dump,stamp
        p=self.image('a.jpg'); ident=self.cat.index('archive',p.name)
        with self.cat.connect() as db:
            db.execute('INSERT INTO suggestions VALUES(?,?,?,?)',(ident,dump(result()),'saved',stamp()))
            db.execute("INSERT INTO historical_items(path_key,source,asset_id,state,error,updated) VALUES(?,?,?,'exception','old reason',?)",
                       (p.name,p.name,ident,stamp()))
        self.scan(); j=self.worker(); j.maintenance=True
        job=h.start(j,confirmed=True,recover=True,recover_all=True)['job']
        with self.cat.connect() as db:
            self.assertEqual(tuple(db.execute('SELECT state,error FROM historical_items WHERE path_key=?',(p.name,)).fetchone()),
                             ('exception','old reason'))
        h.action(j,job,'stop',confirmed=True); self.wait_state(job,('paused',))
        j.maintenance=False; j.wake.set(); h.action(j,job,'resume',confirmed=True); self.wait_state(job)
        self.assertEqual(self.scan()['counts']['filed'],1)

    def test_selected_subset_and_resource_pause(self):
        self.image('a.jpg'); self.image('b.jpg'); self.image('c.jpg')
        self.scan()
        def denied(path):
            raise RuntimeError('GPU work is paused while another workload owns the GPU.')
        j=self.worker(denied)
        with self.assertRaises(ValueError): h.start(j,confirmed=True,names=['../a.jpg'])
        job=h.start(j,confirmed=True,names=['b.jpg'])['job']
        self.wait_state(job,('paused',))
        self.assertTrue((self.root/'b.jpg').exists())
        j.classifier=lambda p:(result(),'test')
        h.action(j,job,'resume',confirmed=True); self.wait_state(job)
        self.assertTrue((self.root/'a.jpg').exists())
        self.assertFalse((self.root/'b.jpg').exists())
        h.accept(self.cat,job,confirmed=True)
        self.assertTrue(self.scan()['accepted'])

    def test_reviewed_metadata_reused_and_reappeared_source_protected(self):
        p=self.image('a.jpg'); original=p.read_bytes()
        ident=self.cat.index('archive',p.name)
        self.cat.review(ident,{'title':'Mountain lake','description':'A mountain lake at sunrise.',
                               'category':'nature','tags':['lake'],'status':'reviewed'})
        def unexpected(path):
            raise AssertionError('Reviewed metadata must be reused')
        self.scan(); j=self.worker(unexpected)
        job=h.start(j,confirmed=True,limit=1)['job']; self.wait_state(job)
        p.write_bytes(original)
        h.invalidate(self.cat)
        data=self.scan()
        self.assertEqual(data['items'][0]['state'],'reappeared')
        with self.assertRaises(ValueError): h.start(j,confirmed=True,limit=1)
        self.assertEqual(p.read_bytes(),original)

    def test_shutdown_pauses_with_pending_items(self):
        self.image('a.jpg'); self.image('b.jpg')
        entered, release = threading.Event(), threading.Event()
        def classify(path):
            entered.set(); release.wait(5)
            return result(),'test'
        self.scan(); j=self.worker(classify)
        job=h.start(j,confirmed=True,limit=2)['job']
        self.assertTrue(entered.wait(5))
        j.stop.set(); release.set()
        self.wait_state(job,('paused',))
        self.assertTrue((self.root/'b.jpg').exists())


if __name__ == '__main__':
    unittest.main()
