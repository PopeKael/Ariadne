import tempfile
import unittest
from pathlib import Path
from PIL import Image
from irl.catalogue import Catalogue, digest
from irl.filing import _file_asset, file_asset
from irl import batches


class FilingContinuationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.inbox=root/'inbox'; self.archive=root/'archive'
        self.inbox.mkdir(); self.archive.mkdir()
        self.cat=Catalogue(root/'data',{'inbox':self.inbox,'archive':self.archive})
        self.ids=[]; self.ops=[]
        for n in range(2):
            name=f'workshop-tool-{n}.png'
            Image.new('RGB',(32,32),'red').save(self.inbox/name)
            ident=self.cat.index('inbox',name)
            self.cat.review(ident,{'title':'Workshop Tool One','category':'technology',
                'description':'A red workshop tool.','tags':['tool']})
            op=_file_asset(self.cat,ident)
            self.cat.exception(ident,'Filing approval disputed. Verified archive copy and incoming source retained. Review before any cleanup.')
            self.ids.append(ident);self.ops.append(op)

    def test_resume_existing_batch_without_analysis(self):
        with self.cat.connect() as db:
            db.execute("UPDATE operations SET state='verified_destination' WHERE id=?",(self.ops[0]['operation'],))
        rows=batches.selection_state(self.cat,self.ids)
        self.assertTrue(all(r['workflow']=='filing' for r in rows))
        group=batches.create(self.cat,self.ids)['id']
        prepared=batches.prepare(self.cat,group)
        self.assertFalse(prepared['errors'])
        entries=[dict(id=i,token=p['token'],destination=p['relative'],acknowledged=True)
                 for i,p in prepared['plans'].items()]
        self.assertEqual(2,len(entries))
        saved=self.cat.data/'retained-inbox'/(self.ops[0]['operation']+'.original')
        saved.parent.mkdir();saved.write_bytes((self.inbox/'workshop-tool-0.png').read_bytes())
        batches.consume_authorization(group,entries,prepared['authorization'])
        with self.assertRaises(ValueError):
            batches.consume_authorization(group,entries,prepared['authorization'])
        batches.approve(self.cat,group,entries)
        for e in entries:
            file_asset(self.cat,e['id'],True,e['destination'])
            a=self.cat.get(e['id'])
            self.assertEqual('filed',a['lifecycle'])
            self.assertFalse(self.cat.path('inbox',a['path']).exists())
            self.assertEqual(a['sha256'],digest(self.cat.path('archive',e['destination'])))
        self.assertTrue(saved.exists())

    def test_changed_archive_blocks_cleanup(self):
        info=batches.continuation_info(self.cat,self.ids[0])
        self.cat.path('archive',info['destination']).write_bytes(b'changed')
        with self.assertRaises(ValueError): batches.continuation_plan(self.cat,info)
        self.assertTrue((self.inbox/'workshop-tool-0.png').exists())
        with self.assertRaises(ValueError): file_asset(self.cat,self.ids[0],True,info['destination'])
        self.assertTrue((self.inbox/'workshop-tool-0.png').exists())
