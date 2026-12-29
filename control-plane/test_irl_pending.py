import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from irl import batches, pending, preparation
from irl.catalogue import Catalogue, stamp
from irl.jobs import Jobs


class PendingBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.inbox=root/'inbox'; self.archive=root/'archive'
        self.inbox.mkdir(); self.archive.mkdir()
        self.cat=Catalogue(root/'data',{'inbox':self.inbox,'archive':self.archive})
        self.ids=[]
        for n in range(3):
            p=self.inbox/f'tool-{n}.png'
            Image.new('RGB',(20,20),(n*60,0,0)).save(p)
            self.ids.append(self.cat.index('inbox',p.name))
        self.job=str(uuid.uuid4())
        with self.cat.connect() as db:
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?)',
                       (self.job,'classify','paused','{}',stamp(),stamp(),'interrupted'))
            for ident in self.ids:
                db.execute("INSERT INTO job_items(job_id,item,state) VALUES(?,?,'done')",(self.job,ident))
                payload={'short_name':'Workshop Tool Shelf','category':'technology','asset_type':'graphic',
                         'description':'A shelf of workshop tools.','tags':['tools'],'confidence':0.99}
                db.execute('INSERT INTO suggestions VALUES(?,?,?,?)',(ident,json.dumps(payload),'fixture',stamp()))
                db.execute("UPDATE assets SET status='needs_review' WHERE id=?",(ident,))

    def preview(self):
        run=pending.start(self.cat)
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            state=pending.status(run['batch'],run['run'])
            if state['state']!='running': break
            time.sleep(.01)
        self.assertEqual('completed',state['state'])
        return run,state

    def test_recovery_is_stable_and_honours_deferrals(self):
        self.assertEqual(3,pending.discover(self.cat)['count'])
        a=pending.snapshot(self.cat); b=pending.snapshot(self.cat)
        self.assertEqual(a,b)
        self.assertEqual(set(self.ids),set(pending.checked_snapshot(self.cat,a['batch'])))
        with self.cat.connect() as db:
            db.execute('INSERT INTO batch_deferrals VALUES(?,?,?)',(self.job,self.ids[0],stamp()))
            db.execute('INSERT INTO filing_batch_exclusions VALUES(?,?,?)',(a['batch'],self.ids[1],stamp()))
        self.assertEqual(1,pending.discover(self.cat)['count'])
        self.assertNotEqual(a['batch'],pending.snapshot(self.cat)['batch'])

    def test_preview_then_explicit_approval_uses_durable_filing(self):
        run,state=self.preview()
        self.assertEqual(3,state['ready'])
        self.assertTrue(state['authorization'])
        self.assertEqual(3,len(pending.page(run['batch'],run['run'],0)['items']))
        self.assertEqual([],list(self.archive.iterdir()))
        jobs=Jobs(self.cat,allow_writes=True,allow_cleanup=True)
        self.addCleanup(jobs.close)
        with self.assertRaises(ValueError):
            pending.submit(self.cat,jobs,run['batch'],state['authorization'],False)
        result=pending.submit(self.cat,jobs,run['batch'],state['authorization'],True)
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            detail=jobs.detail(result['job'])
            if detail['job']['state'] not in ('queued','running'): break
            time.sleep(.03)
        self.assertEqual('completed',detail['job']['state'],detail)
        self.assertEqual(0,detail['job']['failed'])
        self.assertEqual(0,pending.discover(self.cat)['count'])
        with self.cat.connect() as db:
            request=json.loads(db.execute('SELECT request FROM jobs WHERE id=?',(result['job'],)).fetchone()[0])
        self.assertNotIn('approval',request)
        self.assertEqual(3,len(list(self.archive.rglob('*.png'))))
        with self.assertRaises(ValueError):
            pending.submit(self.cat,jobs,run['batch'],state['authorization'],True)

    def test_changed_metadata_cannot_be_approved(self):
        run,state=self.preview()
        self.cat.review(self.ids[0],{'title':'Changed title','category':'technology',
            'description':'Changed by the operator.','tags':['changed']})
        jobs=Jobs(self.cat,allow_writes=True,allow_cleanup=True)
        self.addCleanup(jobs.close)
        result=pending.submit(self.cat,jobs,run['batch'],state['authorization'],True)
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            detail=jobs.detail(result['job'])
            if detail['job']['state']=='paused': break
            time.sleep(.03)
        self.assertEqual('paused',detail['job']['state'])
        self.assertEqual([],list(self.archive.rglob('*.png')))

    def test_snapshot_has_no_ten_thousand_item_limit(self):
        ids=[str(uuid.uuid4()) for _ in range(10001)]
        with self.cat.connect() as db:
            db.executemany("""INSERT INTO assets(id,root,path,path_key,sha256,size,mtime_ns,width,height,format,title,created)
                VALUES(?,'inbox',?,?,?,1,1,1,1,'PNG','Fixture',?)""",
                ((i,i+'.png',i+'.png',i,stamp()) for i in ids))
            db.executemany('INSERT INTO suggestions VALUES(?,?,?,?)',((i,'{}','fixture',stamp()) for i in ids))
            db.executemany("INSERT INTO job_items(job_id,item,state) VALUES(?,?,'done')",((self.job,i) for i in ids))
        snapshot=pending.snapshot(self.cat)
        self.assertEqual(10004,snapshot['count'])
        self.assertEqual(10004,len(batches.members(self.cat,snapshot['batch'])[1]))


if __name__=='__main__': unittest.main()
