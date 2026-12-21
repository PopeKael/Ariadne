"""Portable media names and embedded metadata. Existing assets are never renamed."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import struct
import uuid
import zlib
from urllib.parse import quote

DEFAULTS = {'creator': 'Warren Gerdes', 'project': ''}


def attachment_disposition(filename):
    """Preserve the stored basename in browser downloads using RFC 5987."""
    name = str(filename).replace('\\', '/').rsplit('/', 1)[-1].replace('\r', '').replace('\n', '')
    fallback = re.sub(r'[^a-zA-Z0-9._-]', '_', name) or 'download'
    return f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(name, safe="")}'


def defaults(value=None):
    value = value if isinstance(value, dict) else {}
    return {k: str(value.get(k, v) or '').strip()[:120] for k, v in DEFAULTS.items()}


def source_name(filename):
    stem = Path(str(filename).replace('\\', '/')).stem
    stem = re.sub(r'^ariadne-(?:video-)?', '', stem, flags=re.I)
    stem = re.sub(r'-\d{8}T\d{12}Z-[a-f0-9]{8}$', '', stem)
    return '' if re.fullmatch(r'[a-f0-9-]{32,36}', stem, re.I) else stem


def png_title(data):
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return ''
    offset = 8
    while offset + 12 <= len(data):
        size = struct.unpack('!I', data[offset:offset+4])[0]
        kind = data[offset+4:offset+8]
        if offset + size + 12 > len(data): break
        if kind == b'iTXt':
            body = data[offset+8:offset+8+size]
            if body.startswith(b'Title\0\0\0\0\0'):
                return body[10:].decode('utf-8', errors='replace')[:120]
        offset += size + 12
    return ''


def asset_identity(name, kind, creator='', project='', source=''):
    now = datetime.now(timezone.utc)
    label = str(name or '').strip() or (source_name(source) if source else '') or kind
    slug = re.sub(r'[^a-zA-Z0-9_-]+', '-', label).strip('-_')[:64] or kind
    stamp = now.strftime('%Y%m%dT%H%M%S%fZ')
    return {'name': label[:120], 'created_at': now.isoformat(), 'creator': str(creator or '')[:120],
            'project': str(project or '')[:120], 'filename_stem': f'ariadne-{slug}-{stamp}-{uuid.uuid4().hex[:8]}'}


def embed_png(data, provenance):
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('ComfyUI output is not a PNG.')
    def chunk(kind, body):
        return struct.pack('!I', len(body)) + kind + body + struct.pack('!I', zlib.crc32(kind+body) & 0xffffffff)
    fields = {'Title': provenance.get('name', ''), 'Author': provenance.get('creator', ''),
              'Creation Time': provenance.get('created_at', ''), 'Project': provenance.get('project', ''),
              'Ariadne Provenance': json.dumps(provenance, ensure_ascii=False)}
    # Insert international text chunks before the first image data chunk.
    offset = 8
    while offset + 12 <= len(data):
        size = struct.unpack('!I', data[offset:offset+4])[0]
        if data[offset+4:offset+8] == b'IDAT':
            extra = b''.join(chunk(b'iTXt', k.encode('latin1') + b'\0\0\0\0\0' + str(v).encode('utf-8'))
                             for k, v in fields.items() if v)
            return data[:offset] + extra + data[offset:]
        offset += size + 12
    raise ValueError('PNG has no image data.')


def tag_video(path, identity, provenance, ffmpeg):
    import os
    import subprocess
    path = Path(path)
    temporary = path.with_suffix('.metadata.mp4')
    try:
        args = [ffmpeg, '-v', 'error', '-y', '-i', str(path), '-map', '0', '-c', 'copy', '-movflags', 'use_metadata_tags']
        for key, value in {'title': identity['name'], 'artist': identity['creator'],
                           'creation_time': identity['created_at'], 'album': identity['project'],
                           'comment': json.dumps(provenance, ensure_ascii=False)}.items():
            if value:
                args.extend(['-metadata', f'{key}={value}'])
        subprocess.run(args + [str(temporary)], check=True, capture_output=True)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
