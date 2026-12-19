"""Small loopback WebSocket reader for ComfyUI events, using the standard library."""
import base64
import hashlib
import os
import socket
import struct
import time
from urllib.parse import urlsplit, urlencode


class ComfySocket:
    def __init__(self, base, client_id):
        url = urlsplit(base)
        if url.scheme != 'http' or url.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('ComfyUI progress must use a loopback HTTP endpoint.')
        self.address = (url.hostname, url.port or 80)
        self.path = (url.path.rstrip('/') or '') + '/ws?' + urlencode({'clientId': client_id})
        self.sock = None
        self.buffer = bytearray()
        self.fragments = bytearray()
        self.fragment_type = None

    def __enter__(self):
        self.sock = socket.create_connection(self.address, timeout=5)
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            host = f'[{self.address[0]}]' if ':' in self.address[0] else self.address[0]
            self.sock.sendall((f'GET {self.path} HTTP/1.1\r\nHost: {host}:{self.address[1]}\r\n'
                f'Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n'
                'Sec-WebSocket-Version: 13\r\n\r\n').encode())
            while b'\r\n\r\n' not in self.buffer:
                data = self.sock.recv(4096)
                if not data or len(self.buffer) > 16384:
                    raise OSError('Invalid ComfyUI WebSocket handshake.')
                self.buffer.extend(data)
            header, rest = self.buffer.split(b'\r\n\r\n', 1)
            self.buffer = bytearray(rest)
            expected = base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest())
            lines = bytes(header).split(b'\r\n')
            headers = {k.lower(): v for k, v in (line.split(b':', 1) for line in lines[1:] if b':' in line)}
            if b' 101 ' not in lines[0] or headers.get(b'sec-websocket-accept', b'').strip() != expected:
                raise OSError('ComfyUI rejected the WebSocket handshake.')
            return self
        except BaseException:
            self.sock.close()
            raise

    def __exit__(self, *args):
        if self.sock:
            self.sock.close()

    def _send_control(self, opcode, payload):
        mask = os.urandom(4)
        self.sock.sendall(bytes((0x80 | opcode, 0x80 | len(payload))) + mask +
                          bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv(self, timeout=1):
        deadline = time.monotonic() + timeout
        while True:
            b = self.buffer
            if len(b) >= 2:
                final, opcode, masked, size = bool(b[0]&128), b[0]&15, bool(b[1]&128), b[1]&127
                offset = 2
                if size == 126 and len(b) >= 4:
                    size, offset = struct.unpack('!H', b[2:4])[0], 4
                elif size == 127 and len(b) >= 10:
                    size, offset = struct.unpack('!Q', b[2:10])[0], 10
                elif size in (126, 127):
                    size = None
                if masked or (size is not None and size > 32 * 1024 * 1024):
                    raise OSError('Invalid ComfyUI WebSocket frame.')
                if size is not None and len(b) >= offset + size:
                    # Preview images are irrelevant to progress. Avoid copying them.
                    if opcode == 2 or (opcode == 0 and self.fragment_type == 2):
                        del b[:offset+size]
                        self.fragment_type = None if final else 2
                        if final: return b''
                        continue
                    payload = bytes(b[offset:offset+size]); del b[:offset+size]
                    if opcode == 8:
                        raise OSError('ComfyUI closed the progress connection.')
                    if opcode == 9:
                        self._send_control(10, payload); continue
                    if opcode == 10:
                        continue
                    if opcode in (1, 2):
                        self.fragment_type = opcode; self.fragments.clear()
                    elif opcode != 0 or self.fragment_type is None:
                        raise OSError('Invalid ComfyUI WebSocket opcode.')
                    self.fragments.extend(payload)
                    if len(self.fragments) > 32 * 1024 * 1024:
                        raise OSError('ComfyUI WebSocket message too large.')
                    if final:
                        kind, message = self.fragment_type, bytes(self.fragments)
                        self.fragment_type = None; self.fragments.clear()
                        return message.decode('utf-8') if kind == 1 else message
                    continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            self.sock.settimeout(remaining)
            data = self.sock.recv(65536)
            if not data:
                raise OSError('ComfyUI progress connection ended.')
            b.extend(data)
