import hashlib
from pathlib import Path
import tempfile
import unittest

from PIL import Image
from irl import webapi


class TransferNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.inbox = self.root / 'inbox'
        self.inbox.mkdir()
        self.source = self.inbox / 'study.png'
        Image.new('RGB', (12, 12), 'blue').save(self.source)
        self.cat, self.jobs = webapi.configure(self.root / 'data', {'inbox': self.inbox})
        self.asset = self.cat.index('inbox', 'study.png')
        self.original_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def tearDown(self):
        self.jobs.close()
        webapi._instance = None
        self.temp.cleanup()

    def transfer(self):
        status, _, _ = webapi.dispatch('POST', '/irl/api/v1/assets/' + self.asset + '/import',
                                       {}, importer=lambda *args: {'id': 'vrl-test', 'duplicate': False})
        self.assertEqual(status, 200)

    def receipts(self):
        return webapi.dispatch('GET', '/irl/api/v1/transfers')[2]

    def test_dismissal_survives_restart_and_new_transfers_appear(self):
        self.transfer()
        first = self.receipts()[0]['receipt_id']
        self.assertEqual(webapi.dispatch('POST', f'/irl/api/v1/transfers/{first}/dismiss', {})[0], 200)
        webapi.dispatch('POST', f'/irl/api/v1/transfers/{first}/dismiss', {})
        self.assertEqual(self.receipts(), [])
        self.cat, self.jobs = webapi.configure(self.root / 'data', {'inbox': self.inbox})
        self.assertEqual(self.receipts(), [])
        self.transfer()
        second = self.receipts()[0]['receipt_id']
        self.assertNotEqual(first, second)
        with self.cat.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE action='vrl_transferred'").fetchone()[0], 2)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.original_hash)

    def test_only_transfer_events_can_be_dismissed(self):
        with self.cat.connect() as db:
            self.cat.event(db, 'unrelated', self.asset, {})
            seq = db.execute('SELECT max(seq) FROM events').fetchone()[0]
        with self.assertRaisesRegex(ValueError, 'not found'):
            webapi.dispatch('POST', f'/irl/api/v1/transfers/{seq}/dismiss', {})
        self.assertEqual(self.receipts(), [])
