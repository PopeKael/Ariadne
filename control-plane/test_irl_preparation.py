import threading
import time
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from irl import preparation, webapi
from irl.catalogue import Catalogue


class PreparationTests(unittest.TestCase):
    def setUp(self):
        with preparation._lock:
            preparation._runs.clear()

    def test_slow_preview_returns_immediately_and_shares_running_work(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def describe(cat, ident):
            entered.set()
            if not release.wait(5): raise RuntimeError('test timed out')
            return {'id': ident}
        with patch.object(preparation.batches, 'members', return_value=({'created':'now'}, ['a'], set())), \
             patch.object(preparation.batches, 'describe', side_effect=describe), \
             patch.object(preparation.batches, 'prepare', return_value={'plans':{}, 'authorization':None}) as prepare:
            first = preparation.start(object(), 'batch')
            self.assertTrue(entered.wait(2))
            self.assertEqual(first, preparation.start(object(), 'batch'))
            self.assertEqual('running', preparation.status('batch', first['id'])['state'])
            with self.assertRaises(KeyError): preparation.status('other', first['id'])
            release.set()
            end = time.monotonic() + 3
            while time.monotonic() < end:
                state = preparation.status('batch', first['id'])
                if state['state'] != 'running': break
                time.sleep(.01)
            self.assertEqual('completed', state['state'])
            self.assertEqual('a', state['data']['items'][0]['id'])
            self.assertEqual({'a':{'id':'a','deferred':False}}, prepare.call_args.kwargs['entries'])

    def test_failure_is_reported_as_status(self):
        with patch.object(preparation.batches, 'members', return_value=({'created':'now'}, ['a'], set())), \
             patch.object(preparation.batches, 'describe', side_effect=RuntimeError('offline')), \
             patch.object(preparation.logging, 'exception'):
            run = preparation.start(object(), 'batch')
            end = time.monotonic() + 3
            while time.monotonic() < end:
                state = preparation.status('batch', run['id'])
                if state['state'] != 'running': break
                time.sleep(.01)
            self.assertEqual('failed', state['state'])
            self.assertIn('Retry', state['error'])

    def test_routes_preserve_json_contract(self):
        batch = '89f89c96-84c8-4eaa-b904-d6fccaa55874'
        run = '89f89c96-84c8-4eaa-b904-d6fccaa55875'
        with patch.object(webapi, '_instance', (object(), object())), \
             patch.object(preparation, 'start', return_value={'id':run}) as start, \
             patch.object(preparation, 'status', return_value={'state':'running'}) as status:
            self.assertEqual({'id':run}, webapi.dispatch('POST', f'/irl/api/v1/batches/{batch}/prepare-start', {})[2])
            self.assertEqual({'state':'running'}, webapi.dispatch('GET', f'/irl/api/v1/batches/{batch}/preparations/{run}')[2])
            start.assert_called_once()
            status.assert_called_once_with(batch,run)

    def test_real_preview_preserves_source_and_matches_approval_token(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inbox, archive = root/'inbox', root/'archive'
            inbox.mkdir(); archive.mkdir()
            image = inbox/'workshop.png'
            Image.new('RGB', (16,16), 'red').save(image)
            original = image.read_bytes()
            cat = Catalogue(root/'data', {'inbox':inbox,'archive':archive})
            asset = cat.index('inbox', image.name)
            cat.review(asset, {'title':'Workshop Tool Shelf','category':'technology',
                'description':'A shelf of workshop tools.','tags':['tools'],
                'details':{'asset_type':'graphic'}})
            batch = preparation.batches.create(cat,[asset])['id']
            run = preparation.start(cat,batch)['id']
            end = time.monotonic()+10
            while time.monotonic()<end:
                state = preparation.status(batch,run)
                if state['state'] != 'running': break
                time.sleep(.01)
            self.assertEqual('completed',state['state'])
            item = state['data']['items'][0]
            plan = state['prepared']['plans'][asset]
            self.assertEqual(item['token'],plan['token'])
            self.assertTrue(state['prepared']['authorization'])
            self.assertEqual(original,image.read_bytes())
            self.assertEqual([],list(archive.iterdir()))


if __name__ == '__main__': unittest.main()
