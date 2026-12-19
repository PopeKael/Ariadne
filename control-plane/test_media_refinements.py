import base64
import hashlib
import json
from pathlib import Path
import socket
import struct
import shutil
import subprocess
import tempfile
import threading
import unittest
import zlib

from comfy_socket import ComfySocket
from image_jobs import comfy_progress
from media_assets import asset_identity, embed_png, source_name, png_title, tag_video


class MediaRefinementTests(unittest.TestCase):
    def test_names_are_unique_safe_and_inherited(self):
        first = asset_identity('Harbour / dawn', 'image', 'Warren', 'Film')
        second = asset_identity('Harbour / dawn', 'image')
        self.assertNotEqual(first['filename_stem'], second['filename_stem'])
        self.assertNotIn('/', first['filename_stem'])
        inherited = asset_identity('', 'video', source=first['filename_stem'] + '.png')
        self.assertEqual(inherited['name'], 'Harbour-dawn')
        self.assertEqual(source_name('ariadne-video-' + 'a'*32 + '.mp4'), '')

    def test_png_metadata_preserves_image_chunks(self):
        def chunk(kind, body):
            return struct.pack('!I', len(body))+kind+body+struct.pack('!I', zlib.crc32(kind+body)&0xffffffff)
        png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', b'header') + chunk(b'IDAT', b'pixels') + chunk(b'IEND', b'')
        tagged = embed_png(png, {'name':'Dawn', 'creator':'Warren', 'project':'Film', 'prompt':'sea'})
        self.assertIn(b'Ariadne Provenance', tagged)
        self.assertEqual(png_title(tagged), 'Dawn')
        self.assertIn(chunk(b'IDAT', b'pixels'), tagged)
        with self.assertRaises(ValueError):
            embed_png(b'not png', {})

    def test_loopback_handshake_and_live_progress(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0)); listener.listen(1)
        port = listener.getsockname()[1]
        received = threading.Event()
        def server():
            with listener, listener.accept()[0] as client:
                request = client.recv(4096).decode()
                key = next(line.split(': ', 1)[1] for line in request.split('\r\n') if line.startswith('Sec-WebSocket-Key:'))
                accept = base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
                client.sendall(f'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n'.encode())
                for message in ({'type':'executing','data':{'prompt_id':'mine','node':'13'}},
                                {'type':'progress','data':{'value':1,'max':2}}):
                    payload = json.dumps(message).encode()
                    client.sendall(bytes([0x81, len(payload)]) + payload)
                received.wait(2)
        worker = threading.Thread(target=server, daemon=True); worker.start()
        events = []
        def progress(**event):
            events.append(event)
            if event.get('step') == 1: received.set()
        with comfy_progress(f'http://127.0.0.1:{port}', 'mine', progress, 'video'):
            self.assertTrue(received.wait(3))
        worker.join(2)
        self.assertTrue(any(e.get('stage') == 'Sampling high noise' for e in events))
        self.assertTrue(any(e.get('step') == 1 for e in events))
        with self.assertRaises(ValueError):
            ComfySocket('http://example.com:8188', 'mine')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_video_metadata_remux(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'sample.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=size=32x32:rate=16',
                            '-t','0.25','-c:v','libx264',str(target)], check=True, capture_output=True)
            identity = asset_identity('Dawn', 'video', 'Warren', 'Film')
            tag_video(target, identity, dict(**identity, seed=42), shutil.which('ffmpeg'))
            data = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_format','-of','json',str(target)]))
            tags = data['format']['tags']
            self.assertEqual(tags['title'], 'Dawn')
            self.assertEqual(tags['artist'], 'Warren')
            self.assertIn('42', tags['comment'])
