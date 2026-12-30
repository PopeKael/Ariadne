import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from irl.catalogue import Catalogue
from irl.jobs import Jobs
from irl import historical


class PhotoVaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / 'archive'
        self.root.mkdir()
        self.cat = Catalogue(self.base / 'data', {'archive': self.root})
        self.jobs = None

    def tearDown(self):
        if self.jobs:
            self.jobs.close()
        historical.invalidate(self.cat)
        self.tmp.cleanup()

    def image(self, name):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (20, 12), 'blue').save(p)
        return p

    def test_browsing_does_not_wait_for_historical_schema_write_lock(self):
        self.image('root.jpg')
        self.cat.index('archive', 'root.jpg')
        with self.cat.connect() as db:
            for table in ('historical_items', 'historical_moves', 'historical_acceptance', 'historical_sessions'):
                db.execute('DROP TABLE ' + table)
        writer = sqlite3.connect(self.cat.db)
        writer.execute('BEGIN IMMEDIATE')
        entered = threading.Event()
        original = Catalogue.ensure_historical_schema

        def blocked(cat):
            entered.set()
            return original(cat)

        try:
            started = time.monotonic()
            with patch.object(Catalogue, 'ensure_historical_schema', blocked):
                reopened = Catalogue(self.base / 'data', {'archive': self.root})
                self.jobs = Jobs(reopened)
                self.assertTrue(entered.wait(3))
                self.assertFalse(self.jobs.ready.is_set())
                page = reopened.search(root='archive', compact=True)
                self.assertEqual(page['total'], 1)
                self.assertLess(time.monotonic() - started, 3)
        finally:
            writer.rollback()
            writer.close()
        self.assertTrue(self.jobs.ready.wait(5))

    def test_root_gallery_preserves_metadata_and_exposes_exceptions(self):
        self.image('root.jpg')
        self.image('new.jpg')
        self.image('nested/child.jpg')
        ident = self.cat.index('archive', 'root.jpg')
        self.cat.index('archive', 'nested/child.jpg')
        self.cat.review(ident, {'title':'Reviewed title', 'description':'Original provenance',
                                'category':'nature', 'tags':['tree'], 'status':'reviewed'})
        self.jobs = Jobs(self.cat)
        self.assertTrue(self.jobs.ready.wait(5))
        for _ in range(300):
            scan = historical.discovery(self.cat)
            if not scan.get('scanning'):
                break
            time.sleep(.01)
        self.assertNotIn('error', scan)
        with self.cat.connect() as db:
            db.execute("INSERT INTO historical_items(path_key,source,asset_id,state,error,updated) "
                       "VALUES(?,?,?,'exception','Conflict','now')", ('root.jpg','root.jpg',ident))
        page = self.cat.search(root='archive', compact=True, historical_names=scan['names'])
        rows = {r['filename']:r for r in page['items']}
        self.assertEqual(set(rows), {'root.jpg','new.jpg'})
        self.assertEqual(rows['root.jpg']['title'], 'Reviewed title')
        self.assertEqual(rows['root.jpg']['historical_error'], 'Conflict')
        self.assertEqual(rows['new.jpg']['historical_state'], 'pending')
        self.assertEqual(self.cat.get(ident)['description'], 'Original provenance')


if __name__ == '__main__':
    unittest.main()
