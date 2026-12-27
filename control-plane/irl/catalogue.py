"""Local SQLite index for files retained on their original filesystem."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import uuid

from PIL import Image, ImageOps

EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff', '.bmp', '.gif', '.avif'}
_decode_slots = threading.BoundedSemaphore(2)
_cache_lock = threading.Lock()
_cache_writes = 0
SCHEMA = '''
CREATE TABLE IF NOT EXISTS assets(
 id TEXT PRIMARY KEY, root TEXT NOT NULL, path TEXT NOT NULL, path_key TEXT NOT NULL,
 sha256 TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
 width INTEGER NOT NULL, height INTEGER NOT NULL, format TEXT NOT NULL,
 title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '',
 tags TEXT NOT NULL DEFAULT '[]', metadata TEXT NOT NULL DEFAULT '{}',
 status TEXT NOT NULL DEFAULT 'indexed', created TEXT NOT NULL,
 UNIQUE(root,path_key));
CREATE INDEX IF NOT EXISTS assets_hash ON assets(sha256);
CREATE INDEX IF NOT EXISTS assets_category ON assets(category,status,id);
CREATE INDEX IF NOT EXISTS assets_status ON assets(status,id);
CREATE VIRTUAL TABLE IF NOT EXISTS asset_search USING fts5(id UNINDEXED,title,description,category,tags);
CREATE TRIGGER IF NOT EXISTS asset_insert AFTER INSERT ON assets BEGIN
 INSERT INTO asset_search VALUES(new.id,new.title,new.description,new.category,new.tags); END;
CREATE TRIGGER IF NOT EXISTS asset_delete AFTER DELETE ON assets BEGIN
 DELETE FROM asset_search WHERE id=old.id; END;
CREATE TRIGGER IF NOT EXISTS asset_update AFTER UPDATE ON assets BEGIN
 DELETE FROM asset_search WHERE id=old.id;
 INSERT INTO asset_search VALUES(new.id,new.title,new.description,new.category,new.tags); END;
CREATE TABLE IF NOT EXISTS suggestions(asset_id TEXT PRIMARY KEY REFERENCES assets(id),
 payload TEXT NOT NULL, model TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
 asset_id TEXT, detail TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_asset ON events(asset_id,seq);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
 request TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS job_items(job_id TEXT REFERENCES jobs(id), item TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', PRIMARY KEY(job_id,item));
CREATE INDEX IF NOT EXISTS job_items_state ON job_items(job_id,state,item);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state,created);
PRAGMA user_version=1;
'''


def stamp():
    return datetime.now(timezone.utc).isoformat()


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def is_reparse(path):
    s = path.lstat()
    return path.is_symlink() or bool(getattr(s, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


class Catalogue:
    def __init__(self, data, roots):
        self.data = Path(data).resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.roots = {k: Path(v).absolute() for k, v in roots.items()}
        self.db = self.data / 'catalogue.sqlite3'
        with self.connect() as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1):
                raise ValueError('Unsupported IRL database version.')
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=WAL')
        try:
            with db:
                yield db
        finally:
            db.close()

    def path(self, root, relative):
        if root not in self.roots or not isinstance(relative, str) or not relative:
            raise ValueError('Unknown root or empty path.')
        rel = Path(relative)
        if rel.is_absolute() or rel.drive or rel.root or '..' in rel.parts:
            raise ValueError('Path must be relative to a configured root.')
        base = self.roots[root]
        p = base
        for part in rel.parts:
            p = p / part
            try:
                if is_reparse(p): raise ValueError('Reparse points are not followed.')
            except FileNotFoundError:
                pass
        # Components are relative, contain no parent traversal, and have been
        # checked for reparse points. Avoid resolving every UNC path over SMB.
        return p

    @staticmethod
    def event(db, action, ident, detail):
        db.execute('INSERT INTO events(action,asset_id,detail,created) VALUES(?,?,?,?)',
                   (action, ident, dump(detail), stamp()))

    def discover(self, root):
        for relative, _ in self.discover_entries(root):
            yield relative

    def discover_entries(self, root):
        if root not in self.roots:
            raise ValueError('Unknown root.')
        base = self.roots[root]
        if not base.is_dir():
            raise OSError('Root is offline.')
        stack = [base]
        while stack:
            folder = stack.pop()
            with os.scandir(folder) as entries:
                for entry in entries:
                    p = Path(entry.path)
                    if entry.name.casefold() in {'.codex', '.git', '.cache', '.irl-processing'} or entry.is_symlink():
                        continue
                    # DirEntry caches Windows directory metadata, avoiding a
                    # separate SMB round trip for every archive entry.
                    attrs = getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0)
                    if attrs & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(p)
                    elif entry.is_file(follow_symlinks=False) and p.suffix.lower() in EXTENSIONS:
                        yield p.relative_to(base).as_posix(), entry.stat(follow_symlinks=False)

    def inventory_batch(self, db, root, entries):
        """Index directory facts quickly. Content verification follows separately."""
        for relative, info in entries:
            key = relative.replace('\\', '/').casefold()
            old = db.execute('SELECT id,size,mtime_ns FROM assets WHERE root=? AND path_key=?', (root,key)).fetchone()
            if old and (old['size'], old['mtime_ns']) == (info.st_size, info.st_mtime_ns): continue
            if old:
                db.execute("UPDATE assets SET sha256='',size=?,mtime_ns=?,width=0,height=0,status='needs_review' WHERE id=?",
                           (info.st_size, info.st_mtime_ns, old['id']))
                db.execute('DELETE FROM suggestions WHERE asset_id=?', (old['id'],))
            else:
                db.execute('''INSERT INTO assets(id,root,path,path_key,sha256,size,mtime_ns,width,height,format,title,status,created)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                           (str(uuid.uuid4()),root,relative,key,'',info.st_size,info.st_mtime_ns,0,0,
                            Path(relative).suffix[1:].upper(),Path(relative).stem,'unverified',stamp()))

    def index(self, root, relative):
        key = relative.replace('\\', '/').casefold()
        with self.connect() as db:
            old = db.execute('SELECT * FROM assets WHERE root=? AND path_key=?', (root, key)).fetchone()
        prepared = self.prepare_index(root, relative, old)
        with self.connect() as db:
            return self.store_index(db, prepared)

    def prepare_index(self, root, relative, old=None):
        p = self.path(root, relative)
        if p.suffix.lower() not in EXTENSIONS:
            raise ValueError('Unsupported image extension.')
        key = relative.replace('\\', '/').casefold()
        # Hash and inspect through one open handle to reduce SMB round trips.
        with p.open('rb') as source:
            before = os.fstat(source.fileno())
            if old and old['sha256'] and (old['size'], old['mtime_ns']) == (before.st_size, before.st_mtime_ns):
                return {'id': old['id'], 'unchanged': True}
            h = hashlib.sha256()
            for chunk in iter(lambda: source.read(1024 * 1024), b''): h.update(chunk)
            sha = h.hexdigest()
            source.seek(0)
            with Image.open(source) as im:
                width, height = im.size
                fmt = im.format or p.suffix[1:].upper()
                exif = im.getexif()
                metadata = {k: str(exif[t])[:500] for k, t in [('capture_date', 36867), ('description', 270), ('camera', 272)] if t in exif}
        after = p.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError('Source changed during indexing.')
        ident = old['id'] if old else str(uuid.uuid4())
        return dict(id=ident, root=root, relative=relative, key=key, sha=sha, size=after.st_size,
                    mtime=after.st_mtime_ns, width=width, height=height, fmt=fmt,
                    title=p.stem, metadata=metadata, existing=bool(old), provisional=bool(old and not old['sha256']))

    def store_index(self, db, item):
        ident = item['id']
        if item.get('unchanged'): return ident
        if item['existing']:
            db.execute("UPDATE assets SET sha256=?,size=?,mtime_ns=?,width=?,height=?,format=?,metadata=?,status=CASE WHEN ? AND status='unverified' THEN 'indexed' WHEN ? THEN status ELSE 'needs_review' END WHERE id=?",
                       (item['sha'], item['size'], item['mtime'], item['width'], item['height'], item['fmt'], dump(item['metadata']), item['provisional'], item['provisional'], ident))
            if not item['provisional']: db.execute('DELETE FROM suggestions WHERE asset_id=?', (ident,))
        else:
            db.execute('INSERT INTO assets(id,root,path,path_key,sha256,size,mtime_ns,width,height,format,title,metadata,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (ident, item['root'], item['relative'], item['key'], item['sha'], item['size'], item['mtime'],
                        item['width'], item['height'], item['fmt'], item['title'], dump(item['metadata']), stamp()))
        self.event(db, 'reindexed' if item['existing'] else 'indexed', ident, {'sha256': item['sha']})
        return ident

    @staticmethod
    def unpack(row):
        d = dict(row)
        for key in ('tags', 'metadata'):
            d[key] = json.loads(d[key])
        return d

    def get(self, ident):
        with self.connect() as db:
            row = db.execute('SELECT * FROM assets WHERE id=?', (ident,)).fetchone()
            if not row:
                raise KeyError('Asset not found.')
            result = self.unpack(row)
            suggestion = db.execute('SELECT * FROM suggestions WHERE asset_id=?', (ident,)).fetchone()
            result['suggestion'] = json.loads(suggestion['payload']) if suggestion else None
            result['duplicates'] = [r[0] for r in db.execute('SELECT id FROM assets WHERE sha256=? AND id<>?', (row['sha256'], ident))] if row['sha256'] else []
            return result

    def search(self, q='', root='', status='', category='', offset=0, limit=40):
        where, args = [], []
        for col, val in [('root', root), ('status', status)]:
            if val:
                where.append('a.' + col + '=?'); args.append(val)
        if category:
            where.append('(a.category=? OR substr(a.category,1,length(?)+1)=? || \'/\')')
            args.extend([category, category, category])
        if q.strip():
            # Quote each token as a literal FTS prefix, avoiding query-language injection.
            terms = ['"' + t.replace('"', '""') + '"*' for t in q.split()[:12]]
            where.append('a.id IN (SELECT id FROM asset_search WHERE asset_search MATCH ?)')
            args.append(' AND '.join(terms))
        clause = ' WHERE ' + ' AND '.join(where) if where else ''
        with self.connect() as db:
            total = db.execute('SELECT count(*) FROM assets a' + clause, args).fetchone()[0]
            rows = db.execute('SELECT a.* FROM assets a' + clause + ' ORDER BY a.id LIMIT ? OFFSET ?',
                              [*args, min(100, max(1, limit)), max(0, offset)]).fetchall()
        return {'items': [self.unpack(r) for r in rows], 'total': total}

    def review(self, ident, fields):
        before = self.get(ident)
        title = str(fields.get('title', before['title'])).strip()[:300]
        if not title:
            raise ValueError('Title is required.')
        tags = fields.get('tags', before['tags'])
        if not isinstance(tags, list) or len(tags) > 100:
            raise ValueError('Tags must be a list of at most 100 values.')
        status = fields.get('status', 'reviewed')
        if status not in ('indexed', 'needs_review', 'reviewed', 'unverified'):
            raise ValueError('Invalid review status.')
        after = {'title':title, 'description':str(fields.get('description', before['description']))[:8000],
                 'category':str(fields.get('category', before['category']))[:200],
                 'tags':[str(t)[:100] for t in tags], 'status':status}
        with self.connect() as db:
            db.execute('UPDATE assets SET title=?,description=?,category=?,tags=?,status=? WHERE id=?',
                       (title, after['description'], after['category'], dump(after['tags']), status, ident))
            self.event(db, 'reviewed', ident, {'before': {k: before[k] for k in after}, 'after':after})
        return self.get(ident)

    def undo_review(self, ident):
        current = self.get(ident)
        with self.connect() as db:
            rows = db.execute("SELECT seq,action,detail FROM events WHERE asset_id=? AND action IN ('reviewed','review_undone') ORDER BY seq DESC", (ident,)).fetchall()
            undone = {json.loads(r['detail'])['review_seq'] for r in rows if r['action'] == 'review_undone'}
            row = next((r for r in rows if r['action'] == 'reviewed' and r['seq'] not in undone), None)
            if not row: raise ValueError('No review is available to undo.')
            detail = json.loads(row['detail']); before = detail['before']; after = detail.get('after')
            if after and any(current[k] != v for k,v in after.items()):
                raise ValueError('Metadata changed after review. Resolve the conflict manually.')
            db.execute('UPDATE assets SET title=?,description=?,category=?,tags=?,status=? WHERE id=?',
                       (before['title'],before['description'],before['category'],dump(before['tags']),before['status'],ident))
            self.event(db, 'review_undone', ident, {'review_seq':row['seq']})
        return self.get(ident)

    def content(self, ident):
        item = self.get(ident)
        if not item['sha256']:
            self.index(item['root'], item['path'])
            item = self.get(ident)
        p = self.path(item['root'], item['path'])
        if digest(p) != item['sha256']:
            raise ValueError('Source changed. Reindex before use.')
        return p

    def thumbnail(self, ident):
        global _cache_writes
        item = self.get(ident)
        cache = self.data / 'thumbnails'
        cache.mkdir(exist_ok=True)
        dest = cache / ((item['sha256'] or f"{ident}-{item['mtime_ns']}") + '-320-v1.jpg')
        if dest.exists():
            data = dest.read_bytes()
            try: os.utime(dest, None)
            except OSError: pass
            return data
        with _decode_slots:
            p = self.path(item['root'], item['path']); st = p.stat()
            if (st.st_size, st.st_mtime_ns) != (item['size'], item['mtime_ns']):
                raise ValueError('Source changed. Rescan before preview.')
            try:
                with Image.open(p) as im:
                    im = ImageOps.exif_transpose(im)
                    im.thumbnail((320, 240))
                    out = io.BytesIO(); im.convert('RGB').save(out, 'JPEG', quality=82)
            except Image.DecompressionBombError as exc:
                raise ValueError('Image exceeds the preview safety limit.') from exc
        data = out.getvalue()
        temporary = cache / (str(uuid.uuid4()) + '.tmp')
        temporary.write_bytes(data); os.replace(temporary, dest)
        with _cache_lock:
            _cache_writes += 1
            if _cache_writes % 100 == 0:
                files = sorted(cache.glob('*.jpg'), key=lambda f: f.stat().st_mtime_ns)
                size = sum(f.stat().st_size for f in files)
                for f in files:
                    if size <= 512 * 1024 * 1024: break
                    try:
                        length = f.stat().st_size; f.unlink(); size -= length
                    except OSError: pass
        return data
