import json
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from irl.catalogue import Catalogue, stamp
from irl import batches
from irl.filing import plan_asset
from irl.filing_policy import proposal, validate_filename


class FilingValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.inbox=root/'inbox';self.archive=root/'archive'
        self.inbox.mkdir();self.archive.mkdir()
        self.cat=Catalogue(root/'data',{'inbox':self.inbox,'archive':self.archive})

    def reviewed(self,title,description,category):
        name=title+'.png'
        Image.new('RGB',(24,24),'red').save(self.inbox/name)
        ident=self.cat.index('inbox',name)
        with self.cat.connect() as db:
            db.execute('INSERT INTO suggestions VALUES(?,?,?,?)',(ident,json.dumps({
                'short_name':title,'category':category,'confidence':.7,
                'uncertainty':'Origin cannot be confirmed.'}),'fixture',stamp()))
        self.cat.review(ident,{'title':title,'description':description,'category':category})
        return ident

    def test_approved_short_description_and_distinct_name_collision(self):
        ident=self.reviewed('Studio Portrait','Studio Portrait','people')
        d=batches.describe(self.cat,ident)
        self.assertFalse(d['blocking'])
        self.assertEqual(1,len(d['concerns']))
        group=batches.create(self.cat,[ident])['id']
        prepared=batches.prepare(self.cat,group)
        self.assertTrue(prepared['plans'][ident]['concerns'])
        p=proposal(self.cat,self.cat.get(ident))
        dest=self.cat.path('archive',p['relative']);dest.parent.mkdir(parents=True,exist_ok=True)
        Image.new('RGB',(24,24),'blue').save(dest)
        plan=plan_asset(self.cat,ident)
        self.assertTrue(plan['collision_renamed'])
        self.assertNotEqual(p['relative'],plan['relative'])
        self.assertFalse(plan['duplicate'])
        self.assertTrue((self.inbox/'Studio Portrait.png').exists())

    def test_approved_named_workflow_ignores_old_ai_concern(self):
        ident=self.reviewed('Ariadne News Service Workflow','A flowchart showing the news retrieval and notification process.','technology')
        d=batches.describe(self.cat,ident)
        self.assertFalse(d['blocking']);self.assertFalse(d['concerns'])
        self.assertIsNone(d['confidence']);self.assertEqual('',d['uncertainty'])
        group=batches.create(self.cat,[ident])['id']
        plan=batches.prepare(self.cat,group)['plans'][ident]
        self.assertIn('ariadne-news-service-workflow',plan['filename'])
        validate_filename(plan['filename'])
        with self.assertRaises(ValueError): validate_filename('2026-12-16-ariadne-image-12345678.png')
        self.assertTrue(self.cat.get(ident)['suggestion']['uncertainty'])
