import base64
import hashlib
import io
import tempfile
import time
import unittest
from pathlib import Path

from PIL import Image, PngImagePlugin
from irl.catalogue import Catalogue
from irl.jobs import Jobs
from irl.source_metadata import origin_hint, with_origin_evidence
from irl.transfer import payload


class OperatorCorrectionsTests(unittest.TestCase):
    def test_metadata_only_preserves_approved_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inbox = root / 'inbox'
            inbox.mkdir()
            info = PngImagePlugin.PngInfo()
            info.add_text('parameters', 'Example generation parameters')
            Image.new('RGB', (12, 12)).save(inbox / 'sample.png', pnginfo=info)
            cat = Catalogue(root / 'data', {'inbox':inbox})
            ident = cat.index('inbox', 'sample.png')
            cat.review(ident, {'title':'Approved title','description':'Approved description',
                               'category':'technology','tags':['approved'], 'status':'reviewed'})
            before = cat.get(ident)
            facts = cat.inspect_provenance(ident)['source']
            after = cat.get(ident)
            for field in ('title','description','category','tags','status','details'):
                self.assertEqual(before[field], after[field])
            self.assertEqual('ai-generated', origin_hint(facts)['origin'])
            self.assertEqual('inferred', after['metadata']['source_inspection']['origin_suggestion']['basis'])
            self.assertEqual('ai-generated', with_origin_evidence({'origin':'unknown'}, facts)['origin'])

    def test_camera_and_unknown_evidence_never_confirm_origin(self):
        self.assertEqual('inferred', origin_hint({'exif':{'make':'Camera','model':'One'}})['basis'])
        self.assertEqual('unknown', origin_hint({})['basis'])

    def test_normal_analysis_extracts_evidence_before_proposing_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inbox = root / 'inbox'
            inbox.mkdir()
            info = PngImagePlugin.PngInfo()
            info.add_text('parameters', 'Generation settings')
            Image.new('RGB', (12, 12)).save(inbox / 'sample.png', pnginfo=info)
            cat = Catalogue(root / 'data', {'inbox':inbox})
            ident = cat.index('inbox', 'sample.png')
            jobs = Jobs(cat, classifier=lambda path: ({'origin':'unknown','tags':[]}, 'fixture'))
            try:
                job = jobs.submit('classify', ids=[ident])
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    state = jobs.detail(job)['job']['state']
                    if state in ('completed','paused'): break
                    time.sleep(.03)
                self.assertEqual('completed', state)
                item = cat.get(ident)
                self.assertEqual('ai-generated', item['suggestion']['origin'])
                self.assertEqual('inferred', item['metadata']['source_inspection']['origin_suggestion']['basis'])
            finally:
                jobs.close()

    def test_transfer_keeps_approved_metadata_and_separate_vrl_approval(self):
        item = dict(id='irl-id', sha256='abc', root='archive', path='file.png', title='Approved title',
                    description='Approved description', tags=['one'], category='technology',
                    status='reviewed', details={'origin':'photograph','origin_basis':'confirmed'},
                    metadata={'source_provenance':{'exif':{'make':'Camera'}}})
        body = payload(item, b'image bytes', {})
        self.assertEqual(b'image bytes', base64.b64decode(body['data']))
        self.assertEqual('photograph', body['origin'])
        self.assertFalse(body['approved'])
        self.assertEqual(item['details'], body['provenance']['irl_metadata']['details'])
        self.assertEqual(item['metadata'], body['provenance']['source_metadata'])

    def test_transfer_round_trip_to_vrl(self):
        try:
            from vrl.library import Library
        except ImportError:
            self.skipTest('Standalone VRL module is not installed in this checkout')
        data = io.BytesIO()
        Image.new('RGB', (24, 24), 'blue').save(data, 'PNG')
        raw = data.getvalue()
        item = dict(id='irl-id', sha256=hashlib.sha256(raw).hexdigest(), root='archive',
                    path='blue.png', title='Blue study', description='A blue study.',
                    tags=['blue'], category='nature', status='reviewed',
                    details={'origin':'photograph','origin_basis':'confirmed','origin_evidence':'Operator'},
                    metadata={'source_provenance':{'exif':{'make':'Camera'}}})
        body = payload(item, raw, {})
        with tempfile.TemporaryDirectory() as directory:
            library = Library(Path(directory), {})
            saved = library.register(body, raw)
            self.assertEqual(item['title'], saved['title'])
            self.assertEqual(item['description'], saved['description'])
            self.assertEqual(item['tags'], saved['tags'])
            self.assertEqual(item['details'], saved['provenance']['irl_metadata']['details'])
            self.assertEqual(item['metadata'], saved['provenance']['source_metadata'])
            self.assertFalse(saved['approved'])
            self.assertEqual(raw, library.content(saved['id'])[1])
