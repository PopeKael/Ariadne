"""Local SQLite index for files retained on their original filesystem."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
import uuid

from PIL import Image, ImageOps
from operation_state import BatchActivity
from .diagnostics import stage

EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff', '.bmp', '.gif', '.avif'}
_decode_slots = threading.BoundedSemaphore(2)
_cache_lock = threading.Lock()
_cache_writes = 0
_metrics_lock = threading.Lock()
_metrics = {}


def encode_thumbnail(path):
    with Image.open(path) as im:
        if im.format == 'JPEG':
            # Decode JPEGs at reduced resolution before EXIF transpose.
            # Keep a 2x working image for the final high-quality resize.
            orientation = im.getexif().get(274, 1)
            bw, bh = (240, 320) if orientation in (5, 6, 7, 8) else (320, 240)
            scale = min(1, 2*bw/im.width, 2*bh/im.height)
            im.draft('RGB', (max(1, round(im.width*scale)), max(1, round(im.height*scale))))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((320, 240))
        out = io.BytesIO()
        im.convert('RGB').save(out, 'JPEG', quality=82)
        return out.getvalue()


def measure(name, started):
    elapsed = (time.perf_counter() - started) * 1000
    with _metrics_lock:
        row = _metrics.setdefault(name, {'count': 0, 'total_ms': 0, 'max_ms': 0})
        row['count'] += 1
        row['total_ms'] += elapsed
        row['max_ms'] = max(row['max_ms'], elapsed)


def performance_metrics():
    with _metrics_lock:
        return {name: dict(row, mean_ms=round(row['total_ms']/row['count'], 2))
                for name, row in _metrics.items()}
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
CREATE TABLE IF NOT EXISTS enrichments(id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES assets(id),
 payload TEXT NOT NULL, model TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS enrichments_asset ON enrichments(asset_id,created DESC);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
 asset_id TEXT, detail TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_asset ON events(asset_id,seq);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
 request TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS job_items(job_id TEXT REFERENCES jobs(id), item TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '', PRIMARY KEY(job_id,item));
CREATE INDEX IF NOT EXISTS job_items_state ON job_items(job_id,state,item);
CREATE INDEX IF NOT EXISTS job_items_item ON job_items(item,job_id);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state,created);
CREATE TABLE IF NOT EXISTS batch_deferrals(job_id TEXT NOT NULL REFERENCES jobs(id),
 asset_id TEXT NOT NULL REFERENCES assets(id), created TEXT NOT NULL, PRIMARY KEY(job_id,asset_id));
CREATE TABLE IF NOT EXISTS filing_batches(id TEXT PRIMARY KEY, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS filing_batch_items(batch_id TEXT NOT NULL REFERENCES filing_batches(id),
 asset_id TEXT NOT NULL REFERENCES assets(id), PRIMARY KEY(batch_id,asset_id));
CREATE TABLE IF NOT EXISTS filing_batch_exclusions(batch_id TEXT NOT NULL,
 asset_id TEXT NOT NULL REFERENCES assets(id), created TEXT NOT NULL, PRIMARY KEY(batch_id,asset_id));
CREATE TABLE IF NOT EXISTS asset_details(
 asset_id TEXT PRIMARY KEY REFERENCES assets(id), asset_type TEXT NOT NULL DEFAULT 'image',
 origin TEXT NOT NULL DEFAULT 'unknown', details TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS details_type ON asset_details(asset_type,origin,asset_id);
CREATE INDEX IF NOT EXISTS details_origin ON asset_details(origin,asset_id);
CREATE VIRTUAL TABLE IF NOT EXISTS detail_search USING fts5(id UNINDEXED,terms);
CREATE TRIGGER IF NOT EXISTS details_insert AFTER INSERT ON asset_details BEGIN
 INSERT INTO detail_search(rowid,id,terms) VALUES(new.rowid,new.asset_id,new.details); END;
CREATE TRIGGER IF NOT EXISTS details_delete AFTER DELETE ON asset_details BEGIN
 DELETE FROM detail_search WHERE rowid=old.rowid; END;
CREATE TRIGGER IF NOT EXISTS details_update AFTER UPDATE ON asset_details BEGIN
 DELETE FROM detail_search WHERE rowid=old.rowid;
 INSERT INTO detail_search(rowid,id,terms) VALUES(new.rowid,new.asset_id,new.details); END;
CREATE TABLE IF NOT EXISTS taxonomy(
 name TEXT PRIMARY KEY COLLATE NOCASE, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS acknowledgements(
 operation_id TEXT PRIMARY KEY, revision TEXT NOT NULL, acknowledged TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS exceptions(
 asset_id TEXT PRIMARY KEY REFERENCES assets(id), reason TEXT NOT NULL,
 updated TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS asset_links(
 source_id TEXT NOT NULL REFERENCES assets(id), target_id TEXT NOT NULL REFERENCES assets(id),
 relation TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(source_id,target_id,relation));
CREATE INDEX IF NOT EXISTS links_target ON asset_links(target_id);
'''

SUBJECTS = ('people','places','documents','food','nature','technology','screenshots','vehicles','receipts','other')
ASSET_TYPES = ('image','production thumbnail','overlay','screenshot','graphic','document','photograph','generated artwork')
ORIGINS = ('unknown','photograph','ai-generated','ai-assisted','digital artwork','composite','screenshot')


def image_date(metadata, path, mtime_ns):
    """Prefer a valid capture date, then a dated filename, then filesystem time."""
    raw = metadata.get('capture_date', '') if isinstance(metadata, dict) else ''
    match = re.match(r'^(\d{4})[:-](\d{2})[:-](\d{2})(?:[ T](\d{2}):(\d{2}):(\d{2}))?', str(raw))
    if match:
        try:
            parts = [int(x or 0) for x in match.groups()]
            date = datetime(*parts, tzinfo=timezone.utc)
            if 1900 <= date.year <= datetime.now(timezone.utc).year + 1:
                return date.isoformat(timespec='seconds'), 'capture'
        except ValueError:
            pass
    match = re.match(r'^(\d{4})-(\d{2})-(\d{2})(?:\D|$)', Path(path).name)
    if match:
        try:
            date = datetime(*(int(x) for x in match.groups()), tzinfo=timezone.utc)
            if 1900 <= date.year <= datetime.now(timezone.utc).year + 1:
                return date.isoformat(timespec='seconds'), 'filename'
        except ValueError:
            pass
    try:
        date = datetime.fromtimestamp(mtime_ns / 1e9, timezone.utc)
        return date.isoformat(timespec='seconds'), 'filesystem'
    except (ValueError, OverflowError, OSError):
        return '', 'unknown'


def stamp():
    return datetime.now(timezone.utc).isoformat()


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def store_details(db, ident, details):
    db.execute('''INSERT INTO asset_details(asset_id,asset_type,origin,details) VALUES(?,?,?,?)
       ON CONFLICT(asset_id) DO UPDATE SET asset_type=excluded.asset_type,
       origin=excluded.origin,details=excluded.details''',
       (ident,details.get('asset_type','image'),details.get('origin','unknown'),dump(details)))


def clean_text(value):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', str(value)).strip()


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def is_reparse(path):
    s = path.lstat()
    return path.is_symlink() or bool(getattr(s, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


_thumbnails = BatchActivity('irl', 'IRL thumbnails', 'Generating thumbnails')
SCHEMA += '''
CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, asset_id TEXT NOT NULL,
 destination TEXT NOT NULL, sha256 TEXT NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS operations_asset ON operations(asset_id,updated);
CREATE INDEX IF NOT EXISTS job_items_item_state ON job_items(item,state,job_id);
CREATE VIEW IF NOT EXISTS asset_lifecycle AS
 SELECT a.id, CASE
 WHEN a.root='archive' THEN 'archived'
 WHEN a.status='source_removed' THEN 'filed'
 WHEN EXISTS(SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id WHERE i.item=a.id
   AND i.state IN ('pending','running') AND j.state IN ('queued','running') AND j.kind IN ('file','cleanup')) THEN 'filing'
 WHEN EXISTS(SELECT 1 FROM exceptions e WHERE e.asset_id=a.id AND e.resolved=0) THEN 'exception'
 WHEN EXISTS(SELECT 1 FROM asset_links l WHERE l.source_id=a.id AND l.relation='filed_as') THEN
   CASE WHEN (SELECT o.state FROM operations o WHERE o.asset_id=a.id ORDER BY o.updated DESC LIMIT 1)
     IN ('indexed','retained') THEN 'cleanup_pending' ELSE 'exception' END
 WHEN EXISTS(SELECT 1 FROM operations o WHERE o.asset_id=a.id AND o.state NOT IN ('cleaned')) THEN 'exception'
 WHEN a.status='reviewed' THEN 'ready_to_file'
 WHEN EXISTS(SELECT 1 FROM job_items i JOIN jobs j ON j.id=i.job_id WHERE i.item=a.id
   AND i.state IN ('pending','running') AND j.state IN ('queued','running') AND j.kind='classify') THEN 'analysing'
 WHEN a.status IN ('needs_review','analysed') OR EXISTS(SELECT 1 FROM suggestions s WHERE s.asset_id=a.id) THEN 'awaiting_approval'
 WHEN a.status IN ('indexed','unverified') THEN 'awaiting_analysis'
 ELSE 'exception' END AS state FROM assets a;
'''
_schema_objects = set(re.findall(r'CREATE (?:VIRTUAL )?(?:TABLE|INDEX|TRIGGER|VIEW) IF NOT EXISTS (\w+)', SCHEMA))
_schema_objects.update(('assets_browse_date', 'assets_browse_created', 'assets_browse_title'))


HISTORICAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS historical_items(
 path_key TEXT PRIMARY KEY, source TEXT NOT NULL, asset_id TEXT,
 state TEXT NOT NULL, destination TEXT, error TEXT NOT NULL DEFAULT '',
 job_id TEXT, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS historical_moves(
 id TEXT PRIMARY KEY, path_key TEXT UNIQUE NOT NULL, asset_id TEXT NOT NULL,
 destination TEXT NOT NULL, stage TEXT NOT NULL, sha256 TEXT NOT NULL,
 state TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS historical_acceptance(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), job_id TEXT NOT NULL,
 accepted TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS historical_sessions(
 id TEXT PRIMARY KEY, job_id TEXT NOT NULL, started REAL NOT NULL, ended REAL);
"""
SCHEMA += HISTORICAL_SCHEMA


class Catalogue:
    def __init__(self, data, roots):
        started = time.perf_counter()
        self.data = Path(data).resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.roots = {k: Path(v).absolute() for k, v in roots.items()}
        self.db = self.data / 'catalogue.sqlite3'
        try:
            with stage('catalogue.initialize'):
                self.initialize()
        finally:
            measure('catalogue_initialization', started)

    @staticmethod
    def schema_ready(db):
        # An established WAL catalogue can be browsed while another writer
        # hashes or indexes images. Do not acquire a write lock just to seed
        # already-present defaults on the first HTTP request.
        objects = {r[0] for r in db.execute('SELECT name FROM sqlite_master')}
        if not _schema_objects.issubset(objects):
            return False
        subjects = {r[0].casefold() for r in db.execute('SELECT name FROM taxonomy')}
        if not set(SUBJECTS).issubset(subjects):
            return False
        return (bool(db.execute('SELECT 1 FROM detail_search LIMIT 1').fetchone())
                or not db.execute('SELECT 1 FROM asset_details LIMIT 1').fetchone())

    def initialize(self):
        with self.connect() as db:
            with stage('sqlite.enable_wal', 250):
                if db.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'wal':
                    db.execute('PRAGMA journal_mode=WAL')
            with stage('catalogue.schema_check'):
                version = db.execute('PRAGMA user_version').fetchone()[0]
                ready = version == 2 and self.schema_ready(db)
            if version not in (0, 1, 2):
                raise ValueError('Unsupported IRL database version.')
            if ready:
                return
            with stage('catalogue.schema_install'):
                db.executescript(SCHEMA)
            if version < 2:
                # Build the ordering keys once using catalogue facts only.
                # Avoid rebuilding FTS entries for the backfill.
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    db.execute("ALTER TABLE assets ADD COLUMN image_date TEXT NOT NULL DEFAULT ''")
                    db.execute("ALTER TABLE assets ADD COLUMN date_source TEXT NOT NULL DEFAULT ''")
                    db.execute('DROP TRIGGER asset_update')
                    rows = db.execute('SELECT id,metadata,path,mtime_ns FROM assets').fetchall()
                    db.executemany('UPDATE assets SET image_date=?,date_source=? WHERE id=?',
                        ((*image_date(json.loads(r['metadata']), r['path'], r['mtime_ns']), r['id']) for r in rows))
                    db.execute('''CREATE TRIGGER asset_update AFTER UPDATE OF title,description,category,tags ON assets BEGIN
                     DELETE FROM asset_search WHERE id=old.id;
                     INSERT INTO asset_search VALUES(new.id,new.title,new.description,new.category,new.tags); END''')
                    db.execute('CREATE INDEX assets_browse_date ON assets(root,image_date DESC,id DESC)')
                    db.execute('CREATE INDEX assets_browse_created ON assets(root,created DESC,id DESC)')
                    db.execute('CREATE INDEX assets_browse_title ON assets(root,title COLLATE NOCASE,id)')
                    db.execute('PRAGMA user_version=2')
            db.execute('CREATE INDEX IF NOT EXISTS assets_browse_date ON assets(root,image_date DESC,id DESC)')
            db.execute('CREATE INDEX IF NOT EXISTS assets_browse_created ON assets(root,created DESC,id DESC)')
            db.execute('CREATE INDEX IF NOT EXISTS assets_browse_title ON assets(root,title COLLATE NOCASE,id)')
            db.executemany('INSERT OR IGNORE INTO taxonomy(name) VALUES(?)', ((x,) for x in SUBJECTS))
            if not db.execute('SELECT 1 FROM detail_search LIMIT 1').fetchone():
                db.execute('INSERT INTO detail_search(rowid,id,terms) SELECT rowid,asset_id,details FROM asset_details')

    def ensure_historical_schema(self):
        with stage('catalogue.historical_schema', 250), self.connect() as db:
            present = {r[0] for r in db.execute('SELECT name FROM sqlite_master')}
            if not {'historical_items','historical_moves','historical_acceptance','historical_sessions'} <= present:
                db.executescript(HISTORICAL_SCHEMA)

    @contextmanager
    def connect(self):
        with stage('sqlite.connect', 250):
            db = sqlite3.connect(self.db, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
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
            old = db.execute('SELECT id,size,mtime_ns,status FROM assets WHERE root=? AND path_key=?', (root,key)).fetchone()
            if old and root == 'inbox' and old['status'] == 'source_removed':
                # A reused path must never rewrite the completed transaction.
                db.execute("""INSERT OR IGNORE INTO exceptions VALUES(?,?,?,0)""",
                           (old['id'], 'A file has reappeared at a filed inbox path. Inspect before registering it again.', stamp()))
                continue
            if old and (old['size'], old['mtime_ns']) == (info.st_size, info.st_mtime_ns): continue
            if old:
                date, source = image_date({}, relative, info.st_mtime_ns)
                db.execute("UPDATE assets SET sha256='',size=?,mtime_ns=?,width=0,height=0,status='needs_review',image_date=?,date_source=? WHERE id=?",
                           (info.st_size, info.st_mtime_ns, date, source, old['id']))
                db.execute('DELETE FROM suggestions WHERE asset_id=?', (old['id'],))
            else:
                db.execute('''INSERT INTO assets(id,root,path,path_key,sha256,size,mtime_ns,width,height,format,title,status,created)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                           (str(uuid.uuid4()),root,relative,key,'',info.st_size,info.st_mtime_ns,0,0,
                            Path(relative).suffix[1:].upper(),Path(relative).stem,'unverified',stamp()))
                date, source = image_date({}, relative, info.st_mtime_ns)
                db.execute('UPDATE assets SET image_date=?,date_source=? WHERE root=? AND path_key=?',
                           (date, source, root, key))

    def index(self, root, relative):
        key = relative.replace('\\', '/').casefold()
        with self.connect() as db:
            old = db.execute('SELECT * FROM assets WHERE root=? AND path_key=?', (root, key)).fetchone()
        prepared = self.prepare_index(root, relative, old)
        with self.connect() as db:
            return self.store_index(db, prepared)

    def prepare_index(self, root, relative, old=None):
        p = self.path(root, relative)
        if root == 'inbox' and old and old['status'] == 'source_removed':
            raise ValueError('This inbox path belongs to a completed filing. Inspect the reappeared file separately.')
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
                nested = {}
                try: nested = exif.get_ifd(34665)
                except (KeyError, ValueError, TypeError, OSError): pass
                metadata = {k: clean_text(exif.get(t, nested.get(t)))[:500]
                            for k, t in [('capture_date', 36867), ('description', 270), ('camera', 272)]
                            if exif.get(t, nested.get(t)) is not None}
                from .source_metadata import exif_dates
                dates = exif_dates(exif,nested)
                if dates: metadata['exif_dates'] = dates
                from .source_metadata import embedded
                metadata.update(embedded(im))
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
            old = db.execute('SELECT metadata FROM assets WHERE id=?', (ident,)).fetchone()
            # Preserve earlier source evidence and provenance during verification.
            metadata = dict(item['metadata'], **json.loads(old['metadata'])) if old else item['metadata']
            db.execute("UPDATE assets SET sha256=?,size=?,mtime_ns=?,width=?,height=?,format=?,metadata=?,status=CASE WHEN ? AND status='unverified' THEN 'indexed' WHEN ? THEN status ELSE 'needs_review' END WHERE id=?",
                       (item['sha'], item['size'], item['mtime'], item['width'], item['height'], item['fmt'], dump(metadata), item['provisional'], item['provisional'], ident))
            if not item['provisional']: db.execute('DELETE FROM suggestions WHERE asset_id=?', (ident,))
        else:
            db.execute('INSERT INTO assets(id,root,path,path_key,sha256,size,mtime_ns,width,height,format,title,metadata,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (ident, item['root'], item['relative'], item['key'], item['sha'], item['size'], item['mtime'],
                        item['width'], item['height'], item['fmt'], item['title'], dump(item['metadata']), stamp()))
        date, source = image_date(item['metadata'], item['relative'], item['mtime'])
        db.execute('UPDATE assets SET image_date=?,date_source=? WHERE id=?', (date, source, ident))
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
            result['lifecycle'] = db.execute('SELECT state FROM asset_lifecycle WHERE id=?',(ident,)).fetchone()[0]
            suggestion = db.execute('SELECT * FROM suggestions WHERE asset_id=?', (ident,)).fetchone()
            result['suggestion'] = json.loads(suggestion['payload']) if suggestion else None
            details = db.execute('SELECT details FROM asset_details WHERE asset_id=?', (ident,)).fetchone()
            result['details'] = json.loads(details[0]) if details else {}
            from .semantic import assess_title, placeholder_title
            kind = result['details'].get('asset_type','image')
            result['title_assessment'] = assess_title(result['title'], kind)
            result['title_is_placeholder'] = placeholder_title(result)
            suggested = (result['suggestion'] or {}).get('short_name')
            result['suggested_title'] = (suggested if result['title_assessment'] != 'meaningful'
                and assess_title(suggested, kind)=='meaningful' else result['title'])
            enrichment = db.execute('SELECT * FROM enrichments WHERE asset_id=? ORDER BY created DESC LIMIT 1', (ident,)).fetchone()
            result['enrichment'] = (dict(enrichment, payload=json.loads(enrichment['payload'])) if enrichment else None)
            result['filing_links'] = [dict(r) for r in db.execute(
                '''SELECT a.id,a.root,a.path,l.relation FROM asset_links l JOIN assets a
                   ON a.id=CASE WHEN l.source_id=? THEN l.target_id ELSE l.source_id END
                   WHERE l.source_id=? OR l.target_id=?''', (ident,ident,ident))]
            source = next((l for l in result['filing_links'] if l['relation']=='filed_as' and l['root']=='inbox'), None)
            result['original_filename'] = result['metadata'].get('original_filename') or Path(source['path'] if source else result['path']).name
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='operations'").fetchone():
                result['filing_operations'] = [dict(r) for r in db.execute(
                    'SELECT id,destination,state,updated FROM operations WHERE asset_id=? ORDER BY updated DESC', (ident,))]
            else:
                result['filing_operations'] = []
            result['duplicates'] = [r[0] for r in db.execute('SELECT id FROM assets WHERE sha256=? AND id<>?', (row['sha256'], ident))] if row['sha256'] else []
            if result['suggestion'] and result['status'] in ('needs_review','analysed'):
                from .batches import candidate
                result['proposed_fields'] = candidate(result,result['suggestion'])
            return result

    def store_enrichment(self, db, ident, result, model, item):
        from .semantic import proposal
        payload = proposal(result, item)
        eid = str(uuid.uuid4())
        db.execute('INSERT INTO enrichments VALUES(?,?,?,?,?)', (eid,ident,dump(payload),model,stamp()))
        self.event(db,'enrichment_suggested',ident,{'enrichment':eid,'model':model})
        return eid

    def save_enrichment(self, ident, result, model, baseline):
        from .semantic import snapshot
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM assets WHERE id=?', (ident,)).fetchone()
            if not row: raise KeyError('Asset not found.')
            d = db.execute('SELECT details FROM asset_details WHERE asset_id=?', (ident,)).fetchone()
            item = self.unpack(row); item['details'] = json.loads(d[0]) if d else {}
            if snapshot(item) != baseline: raise ValueError('Catalogue changed during analysis. Generate again.')
            eid = self.store_enrichment(db,ident,result,model,item)
        return eid

    def accept_enrichment(self, ident, eid, fields):
        from .semantic import approved_fields, snapshot
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM assets WHERE id=?', (ident,)).fetchone()
            if not row: raise KeyError('Asset not found.')
            if row['status']=='source_removed' or (row['root']=='inbox' and db.execute(
                    'SELECT 1 FROM asset_links WHERE source_id=?', (ident,)).fetchone()):
                raise ValueError('Edit the linked archive image instead.')
            e = db.execute('SELECT * FROM enrichments WHERE asset_id=? ORDER BY created DESC LIMIT 1', (ident,)).fetchone()
            if not e or e['id'] != eid: raise ValueError('Suggestions changed. Refresh the review.')
            d = db.execute('SELECT details FROM asset_details WHERE asset_id=?', (ident,)).fetchone()
            item = self.unpack(row); item['details'] = json.loads(d[0]) if d else {}
            p = json.loads(e['payload'])
            # Saving an otherwise empty review can materialize the form's default
            # values. These do not represent a competing semantic decision.
            current = snapshot(item)
            defaults = {'asset_type':'image', 'origin':'unknown'}
            for field in fields if isinstance(fields,list) else []:
                if (field in p['values'] and
                        (current.get(field) == p['values'][field] or
                         (p['baseline'].get(field) in ('', None) and
                          field in defaults and current.get(field) == defaults[field]))):
                    p['baseline'][field] = current.get(field)
            out = approved_fields(item,p,fields)
            after = {k:out.get(k,item[k]) for k in ('title','description','category','tags','status')}
            details = out.get('details',item['details'])
            provenance = dict(details.get('field_provenance',{}))
            for field in fields:
                provenance[field] = {'authority':'operator_approved','source':'ai_suggestion','enrichment':eid}
            details['field_provenance'] = provenance
            db.execute('UPDATE assets SET title=?,description=?,category=?,tags=?,status=? WHERE id=?',
                       (after['title'],after['description'],after['category'],dump(after['tags']),after['status'],ident))
            if details: store_details(db,ident,details)
            self.event(db,'reviewed',ident,{'before':{k:item[k] for k in after},'after':after,
                       'before_details':item['details'],'after_details':details,'enrichment':eid,'accepted':fields})
            for k in fields: p['values'].pop(k, None)
            p['conflicts'] = [k for k in p['conflicts'] if k not in fields]
            p['baseline'] = snapshot(dict(item,**after,details=details))
            db.execute('UPDATE enrichments SET payload=? WHERE id=?', (dump(p),eid))
        return self.get(ident)

    def inspect_provenance(self, ident):
        from .source_metadata import embedded, companions, exif_fields
        from operation_state import operation
        try:
            with operation('irl', 'Source metadata inspection', 'Verifying source metadata'):
                return self._inspect_provenance(ident, embedded, companions, exif_fields)
        except (OSError, ValueError) as exc:
            with self.connect() as db:
                row = db.execute('SELECT metadata FROM assets WHERE id=?', (ident,)).fetchone()
                if row:
                    metadata = json.loads(row[0])
                    metadata['source_inspection'] = {'state':'unavailable','error':str(exc)[:500]}
                    db.execute('UPDATE assets SET metadata=? WHERE id=?', (dump(metadata), ident))
            raise

    def _inspect_provenance(self, ident, embedded, companions, exif_fields):
        item = self.get(ident)
        source = self.content(ident)
        with Image.open(source) as im:
            facts = embedded(im)
            facts['exif'] = exif_fields(im)
            technical = {'width': im.width, 'height': im.height, 'format': im.format or item['format'],
                         'sha256': digest(source)}
        if item['sha256'] and technical['sha256'] != item['sha256']:
            raise ValueError('Source changed during inspection.')
        facts['companions'] = companions(source)
        from .source_metadata import origin_hint
        # Extraction updates technical evidence only, never reviewed catalogue fields.
        hint = origin_hint(facts)
        with self.connect() as db:
            current = db.execute('SELECT metadata FROM assets WHERE id=?', (ident,)).fetchone()
            metadata = json.loads(current[0])
            metadata['source_provenance'] = facts
            metadata['source_inspection'] = {'state':'extracted', 'technical':technical, 'origin_suggestion':hint}
            if (dump(metadata) == current[0] and item['width'] == technical['width']
                    and item['height'] == technical['height'] and item['format'] == technical['format']):
                return {'state':'extracted','technical':technical,'source':facts}
            db.execute('UPDATE assets SET metadata=?,width=?,height=?,format=?,sha256=? WHERE id=?',
                       (dump(metadata),technical['width'],technical['height'],technical['format'],technical['sha256'],ident))
            self.event(db, 'provenance_inspected', ident, {'companions':len(facts['companions'])})
        return {'state':'extracted','technical':technical,'source':facts}

    def search(self, q='', root='', status='', category='', offset=0, limit=40, sort='newest', compact=False,
               asset_type='', origin='', historical_names=None, historical=False, historical_state='',
               historical_reappeared=(), quick=False):
        orders = {
            'newest': 'a.image_date DESC,a.id DESC',
            'oldest': 'a.image_date ASC,a.id ASC',
            'recently_added': 'a.created DESC,a.id DESC',
            'alphabetical': 'a.title COLLATE NOCASE ASC,a.id ASC',
            'relevance': 'a.image_date DESC,a.id DESC',
        }
        if sort not in orders:
            raise ValueError('Unknown sort order.')
        where, args = [], []
        if historical or historical_names is not None:
            if root != 'archive':
                raise ValueError('Historical browsing requires the archive root.')
            where.append("instr(a.path,'/')=0 AND instr(a.path,char(92))=0")
            # Old source records can remain after filing. Only expose a filed
            # path here when discovery has confirmed that a file reappeared.
            if quick:
                where.append("(NOT EXISTS (SELECT 1 FROM historical_items h WHERE h.path_key=a.path_key AND h.state='filed') OR a.path_key IN (SELECT value FROM json_each(?)))")
            else:
                where.append("(a.path_key NOT IN (SELECT path_key FROM historical_items WHERE state='filed') OR a.path_key IN (SELECT value FROM json_each(?)))")
            args.append(dump(list(historical_reappeared)))
        if historical_names is not None:
            where.append('a.path_key IN (SELECT value FROM json_each(?))')
            args.append(dump([name.casefold() for name in historical_names]))
        if historical_state:
            if not historical or historical_state not in ('pending','exception','failure'):
                raise ValueError('Invalid historical state.')
            if historical_state == 'pending':
                where.append("a.path_key NOT IN (SELECT path_key FROM historical_items WHERE state<>'pending')")
            elif historical_state == 'exception':
                where.append("(a.path_key IN (SELECT path_key FROM historical_items WHERE state='exception') OR a.path_key IN (SELECT value FROM json_each(?)))")
                args.append(dump(list(historical_reappeared)))
            else:
                where.append('a.path_key IN (SELECT path_key FROM historical_items WHERE state=?)')
                args.append(historical_state)
        if root == 'inbox' and not status:
            where.append("EXISTS(SELECT 1 FROM asset_lifecycle w WHERE w.id=a.id AND w.state<>'filed')")
        for col, val in [('root', root), ('status', status)]:
            if val:
                states = {'needs_review':'awaiting_approval','awaiting_analysis':'awaiting_analysis',
                          'ready_to_file':'ready_to_file','awaiting_cleanup':'cleanup_pending',
                          'source_removed':'filed','filing':'filing','exception':'exception'}
                if col == 'status' and val in states:
                    where.append('EXISTS(SELECT 1 FROM asset_lifecycle w WHERE w.id=a.id AND w.state=?)')
                    args.append(states[val])
                else:
                    where.append('a.' + col + '=?'); args.append(val)
        for col, val in [('asset_type', asset_type), ('origin', origin)]:
            if val:
                default = 'image' if col == 'asset_type' else 'unknown'
                where.append("coalesce((SELECT d." + col + " FROM asset_details d WHERE d.asset_id=a.id),'" + default + "')=?")
                args.append(val)
        if category:
            where.append('(a.category=? OR substr(a.category,1,length(?)+1)=? || \'/\')')
            args.extend([category, category, category])
        searching = bool(q.strip())
        search_args = []
        if searching:
            # Quote each token as a literal FTS prefix, avoiding query-language injection.
            terms = ['"' + t.replace('"', '""') + '"*' for t in q.split()[:12]]
            search_args = [' AND '.join(terms)] * 2
        clause = ' WHERE ' + ' AND '.join(where) if where else ''
        source = ' FROM assets a' + (''' JOIN (
            SELECT id,min(score) score FROM (
              SELECT id,bm25(asset_search) score FROM asset_search WHERE asset_search MATCH ?
              UNION ALL SELECT id,bm25(detail_search) score FROM detail_search WHERE detail_search MATCH ?
            ) GROUP BY id) hits ON hits.id=a.id''' if searching else '')
        order = 'hits.score,a.id' if searching and sort == 'relevance' else orders[sort]
        with self.connect() as db:
            started = time.perf_counter()
            count_started = time.perf_counter()
            total = None
            if not quick:
                with stage('browse.count', 250):
                    total = db.execute('SELECT count(*)' + source + clause, [*search_args,*args]).fetchone()[0]
            measure('browse_sql_count', count_started)
            fields = ("a.id,a.root,a.path,a.title,a.format,a.width,a.height,a.status,a.image_date,a.date_source,a.created,"
                      "(SELECT state FROM asset_lifecycle w WHERE w.id=a.id) lifecycle,"
                      "(SELECT target_id FROM asset_links l WHERE l.source_id=a.id AND l.relation='filed_as' LIMIT 1) AS linked_asset") if compact else 'a.*'
            if historical or historical_names is not None:
                fields += """,(SELECT state FROM historical_items h WHERE h.path_key=a.path_key) historical_state,
                  (SELECT error FROM historical_items h WHERE h.path_key=a.path_key) historical_error"""
            page_started = time.perf_counter()
            size = min(100, max(1, limit))
            page_source = source
            if quick and historical and not searching and sort in ('newest','oldest'):
                page_source = ' FROM assets a INDEXED BY assets_browse_date'
            with stage('browse.page', 250):
                with stage('browse.sql_execute', 250):
                    cursor = db.execute('SELECT ' + fields + ',coalesce(nullif(a.sha256,\'\'),cast(a.mtime_ns as text)) AS cache_version' + page_source + clause + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?',
                                        [*search_args,*args, size+int(quick), max(0, offset)])
                with stage('browse.sql_fetch', 250):
                    rows = cursor.fetchall()
            has_more = quick and len(rows)>size
            if quick: rows = rows[:size]
            measure('browse_sql_page', page_started)
            measure('browse_sql', started)
        items = [dict(r) if compact else self.unpack(r) for r in rows]
        if compact:
            for item in items: item['filename'] = Path(item.pop('path')).name
        if historical or historical_names is not None:
            for item in items:
                if item.get('historical_state') == 'filed':
                    item['historical_state'] = 'reappeared'
                    item['historical_error'] = 'A file reappeared at a previously filed path. Inspect manually.'
                elif not item.get('historical_state'):
                    item['historical_state'] = 'pending'
        return {'items': items, 'total': total, **({'has_more':has_more} if quick else {})}

    def review(self, ident, fields):
        before = self.get(ident)
        if before['status'] == 'source_removed' or (before['root']=='inbox' and before['filing_links']):
            raise ValueError('Filed transactions cannot be edited through the inbox.')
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
        details = dict(before.get('details') or {})
        supplied = fields.get('details', {})
        if not isinstance(supplied, dict): raise ValueError('Invalid asset details.')
        details.update(supplied)
        kind, origin = details.get('asset_type','image'), details.get('origin','unknown')
        if kind not in ASSET_TYPES or origin not in ORIGINS: raise ValueError('Invalid asset type or origin.')
        details.update(asset_type=kind, origin=origin)
        for key in ('secondary_categories','collections','entities'):
            values = details.get(key, [])
            if not isinstance(values,list) or len(values)>50: raise ValueError('Invalid ' + key)
            details[key] = [clean_text(x)[:100] for x in values if clean_text(x)]
        if details.get('origin_basis','unknown') not in ('unknown','inferred','confirmed'):
            raise ValueError('Invalid origin provenance.')
        details = {k:v for k,v in details.items() if k in ('asset_type','origin','origin_basis','origin_evidence',
                   'secondary_categories','collections','entities','field_provenance')}
        provenance = dict(before.get('details',{}).get('field_provenance',{}))
        for key in ('title','description','category','tags'):
            if after[key] != before[key]: provenance[key] = {'authority':'operator_approved','source':'review'}
        for key in ('asset_type','origin','secondary_categories','collections','entities'):
            if details.get(key) != before.get('details',{}).get(key):
                provenance[key] = {'authority':'operator_approved','source':'review'}
        if provenance: details['field_provenance'] = provenance
        with self.connect() as db:
            db.execute('UPDATE assets SET title=?,description=?,category=?,tags=?,status=? WHERE id=?',
                       (title, after['description'], after['category'], dump(after['tags']), status, ident))
            self.event(db, 'reviewed', ident, {'before': {k: before[k] for k in after}, 'after':after,
                       'before_details':before.get('details', {}), 'after_details':details})
            store_details(db,ident,details)
        return self.get(ident)

    def taxonomy(self, add=None, enabled=None):
        from .filing_policy import safe_component
        with self.connect() as db:
            if add is not None:
                name = safe_component(add).lower()
                if len(name)>60 or '/' in name: raise ValueError('Invalid category.')
                if enabled is None:
                    db.execute('INSERT OR IGNORE INTO taxonomy(name) VALUES(?)', (name,))
                else:
                    if not isinstance(enabled,bool): raise ValueError('Invalid category state.')
                    db.execute('UPDATE taxonomy SET enabled=? WHERE name=?', (int(enabled),name))
            return {'subjects':[r[0] for r in db.execute('SELECT name FROM taxonomy WHERE enabled=1 ORDER BY name')],
                    'all_subjects':[dict(r) for r in db.execute('SELECT name,enabled FROM taxonomy ORDER BY name')],
                    'asset_types':list(ASSET_TYPES), 'origins':list(ORIGINS)}

    def exception(self, ident, reason):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO exceptions VALUES(?,?,?,0)', (ident,str(reason)[:1000],stamp()))

    def link_filed(self, source_id, target_id):
        source, target = self.get(source_id), self.get(target_id)
        if source['root']!='inbox' or target['root']!='archive' or not source['sha256'] or source['sha256']!=target['sha256']:
            raise ValueError('Filing catalogue identities do not match.')
        with self.connect() as db:
            current = db.execute('SELECT status,title,category,description,tags,path FROM assets WHERE id=?', (target_id,)).fetchone()
            empty = (current['status']=='indexed' and current['title']==Path(current['path']).stem
                     and not current['category'] and not current['description'] and json.loads(current['tags'])==[])
            if empty:
                db.execute("UPDATE assets SET title=?,category=?,description=?,tags=?,status='reviewed' WHERE id=?",
                           (source['title'],source['category'],source['description'],dump(source['tags']),target_id))
                d = source.get('details') or {}
                if d:
                    store_details(db,target_id,d)
            db.execute('INSERT OR IGNORE INTO asset_links VALUES(?,?,?,?)', (source_id,target_id,'filed_as',stamp()))
            metadata = dict(target.get('metadata') or {})
            metadata.setdefault('original_filename', Path(source['path']).name)
            sources = list(metadata.get('filing_sources') or [])
            identity = {'asset_id':source_id,'inbox_filename':Path(source['path']).name,
                        'original_filename':source['original_filename'],'relative_path':source['path'],
                        'catalogue_title':source['title'],'sha256':source['sha256']}
            if not any(s.get('asset_id')==source_id for s in sources): sources.append(identity)
            metadata['filing_sources'] = sources
            db.execute('UPDATE assets SET metadata=? WHERE id=?', (dump(metadata),target_id))
            self.event(db,'filing_linked',source_id,{'archive_asset':target_id,'metadata_copied':empty})

    def summary(self):
        with self.connect() as db:
            db.execute('BEGIN')
            counts = dict(db.execute("SELECT w.state,count(*) FROM asset_lifecycle w JOIN assets a ON a.id=w.id WHERE a.root='inbox' GROUP BY w.state"))
            errors = db.execute('SELECT count(*) FROM exceptions WHERE resolved=0').fetchone()[0]
            linked = db.execute("SELECT count(DISTINCT l.target_id) FROM asset_links l WHERE l.relation='filed_as'").fetchone()[0]
            return {'awaiting_analysis':counts.get('awaiting_analysis',0), 'awaiting_review':counts.get('awaiting_approval',0),
                    'ready_to_file':counts.get('ready_to_file',0), 'filed':counts.get('filed',0), 'exceptions':errors,
                    'archive_verified':linked, 'awaiting_cleanup':counts.get('cleanup_pending',0),
                    'filing_in_progress':counts.get('filing',0), 'analysis_in_progress':counts.get('analysing',0),
                    'active_inbox':sum(counts.values())-counts.get('filed',0),
                    'processing':db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]}

    def workflow(self):
        summary = self.summary()
        with self.connect() as db:
            from .job_state import superseded
            paused = [dict(r) for r in db.execute("SELECT id,kind,error FROM jobs WHERE state='paused' ORDER BY updated DESC")
                      if not superseded(db,r['id'],r['kind'])]
            states = dict(db.execute("SELECT state,min(w.id) FROM asset_lifecycle w JOIN assets a ON a.id=w.id WHERE a.root='inbox' GROUP BY state"))
        summary['paused_jobs'] = paused
        if states.get('awaiting_approval'): action = {'kind':'review','asset':states['awaiting_approval'],'label':'Review saved suggestions'}
        elif states.get('ready_to_file'): action = {'kind':'file','asset':states['ready_to_file'],'label':'File approved image'}
        elif states.get('cleanup_pending'): action = {'kind':'cleanup','asset':states['cleanup_pending'],'label':'Inspect interrupted filing'}
        elif summary['exceptions']: action = {'kind':'exceptions','label':'Inspect exceptions'}
        elif paused: action = {'kind':'paused','job':paused[0]['id'],'label':'Inspect paused job','reason':paused[0]['error'] or 'Paused by operator.'}
        elif summary['awaiting_analysis']: action = {'kind':'analyse','label':'Select images for analysis'}
        else: action = {'kind':'browse','label':'Browse active Inbox'}
        summary['next_action'] = action
        return summary

    def approve_suggestions(self, ids):
        if not isinstance(ids,list) or not 1 <= len(ids) <= 100:
            raise ValueError('Select between 1 and 100 suggestions.')
        allowed = self.taxonomy()['subjects']
        unique = list(dict.fromkeys(ids))
        from .filing_policy import inferred_type
        from .semantic import assess_title
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            prepared = []
            for ident in unique:
                row = db.execute('SELECT * FROM assets WHERE id=?', (ident,)).fetchone()
                suggestion = db.execute('SELECT payload FROM suggestions WHERE asset_id=?', (ident,)).fetchone()
                if not row or row['status'] not in ('needs_review','analysed') or row['root']!='inbox' or not suggestion:
                    raise ValueError('Only pending inbox suggestions can be batch approved.')
                item, s = self.unpack(row), json.loads(suggestion[0])
                if s.get('category') not in allowed or not isinstance(s.get('tags',[]),list):
                    raise ValueError('Invalid suggestion category or tags.')
                prior = db.execute('SELECT details FROM asset_details WHERE asset_id=?', (ident,)).fetchone()
                before_details = json.loads(prior[0]) if prior else {}
                kind = inferred_type(dict(item,category=s['category']))
                if kind == 'image' and s['category']=='documents': kind = 'document'
                details = dict(before_details or {'asset_type':kind,'origin':'unknown','origin_basis':'unknown'})
                sub = clean_text(s.get('subcategory','')).replace('/','-')[:100]
                title = item['title']
                if assess_title(title,kind) != 'meaningful' and assess_title(s.get('short_name'),kind)=='meaningful':
                    title = clean_text(s['short_name'])[:300]
                after = {'title':title,'category':s['category']+('/'+sub if sub else ''),
                         'description':str(s.get('description',''))[:8000],
                         'tags':[str(t)[:100] for t in s.get('tags',[])[:100]],'status':'reviewed'}
                prepared.append((ident,item,after,before_details,details))
            for ident,item,after,before_details,details in prepared:
                db.execute('UPDATE assets SET title=?,description=?,category=?,tags=?,status=? WHERE id=?',
                           (after['title'],after['description'],after['category'],dump(after['tags']),'reviewed',ident))
                store_details(db,ident,details)
                self.event(db,'reviewed',ident,{'before':{k:item[k] for k in after},'after':after,
                           'before_details':before_details,'after_details':details})
        return {'approved':unique}

    def undo_review(self, ident):
        current = self.get(ident)
        if current['status'] == 'source_removed' or (current['root']=='inbox' and current['filing_links']):
            raise ValueError('Filed transactions cannot be undone through the inbox.')
        with self.connect() as db:
            rows = db.execute("SELECT seq,action,detail FROM events WHERE asset_id=? AND action IN ('reviewed','review_undone') ORDER BY seq DESC", (ident,)).fetchall()
            undone = {json.loads(r['detail'])['review_seq'] for r in rows if r['action'] == 'review_undone'}
            row = next((r for r in rows if r['action'] == 'reviewed' and r['seq'] not in undone), None)
            if not row: raise ValueError('No review is available to undo.')
            detail = json.loads(row['detail']); before = detail['before']; after = detail.get('after')
            if after and any(current[k] != v for k,v in after.items()):
                raise ValueError('Metadata changed after review. Resolve the conflict manually.')
            if 'after_details' in detail and current.get('details', {}) != detail['after_details']:
                raise ValueError('Asset details changed after review.')
            db.execute('UPDATE assets SET title=?,description=?,category=?,tags=?,status=? WHERE id=?',
                       (before['title'],before['description'],before['category'],dump(before['tags']),before['status'],ident))
            if 'before_details' in detail:
                old = detail['before_details']
                if old:
                    store_details(db,ident,old)
                else:
                    db.execute('DELETE FROM asset_details WHERE asset_id=?', (ident,))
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

    def original(self, ident):
        """Read source pixels on demand without indexing or modifying the source."""
        item = self.get(ident)
        p = self.path(item['root'], item['path'])
        with p.open('rb') as source:
            before = os.fstat(source.fileno())
            if (before.st_size, before.st_mtime_ns) != (item['size'], item['mtime_ns']):
                raise ValueError('Source changed. Rescan before viewing.')
            data = source.read()
            after = os.fstat(source.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Source changed while loading.')
        if item['sha256'] and hashlib.sha256(data).hexdigest() != item['sha256']:
            raise ValueError('Source changed. Rescan before viewing.')
        mime = {'.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.png':'image/png',
                '.webp':'image/webp', '.gif':'image/gif', '.bmp':'image/bmp',
                '.avif':'image/avif'}.get(p.suffix.lower())
        if mime:
            return mime, data
        # Browsers generally cannot decode TIFF. Preserve native pixel dimensions.
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ('RGB', 'RGBA', 'L', 'LA', 'I;16'):
                im = im.convert('RGB')
            out = io.BytesIO(); im.save(out, 'PNG')
        return 'image/png', out.getvalue()

    def thumbnail(self, ident):
        global _cache_writes
        started = time.perf_counter()
        with self.connect() as db:
            item = db.execute('SELECT root,path,sha256,mtime_ns,size FROM assets WHERE id=?', (ident,)).fetchone()
        if not item: raise KeyError('Asset not found.')
        cache = self.data / 'thumbnails'
        cache.mkdir(exist_ok=True)
        dest = cache / ((item['sha256'] or f"{ident}-{item['mtime_ns']}") + '-320-v1.jpg')
        if dest.exists():
            data = dest.read_bytes()
            measure('thumbnail_hit', started)
            return data
        with _decode_slots:
            if dest.exists():
                data = dest.read_bytes()
                measure('thumbnail_hit', started)
                return data
            with _thumbnails.work():
                return self._generate_thumbnail(item, dest, cache, started)

    def _generate_thumbnail(self, item, dest, cache, started):
        global _cache_writes
        access = time.perf_counter()
        p = self.path(item['root'], item['path']); st = p.stat()
        measure('source_stat', access)
        if (st.st_size, st.st_mtime_ns) != (item['size'], item['mtime_ns']):
            raise ValueError('Source changed. Rescan before preview.')
        try:
            data = encode_thumbnail(p)
        except Image.DecompressionBombError as exc:
            raise ValueError('Image exceeds the preview safety limit.') from exc
        temporary = cache / (str(uuid.uuid4()) + '.tmp')
        temporary.write_bytes(data); os.replace(temporary, dest)
        with _cache_lock:
            _cache_writes += 1
            trim = _cache_writes % 1000 == 0
        if trim:
            threading.Thread(target=self.trim_thumbnails, args=(cache,), daemon=True).start()
        measure('thumbnail_generated', started)
        return data

    @staticmethod
    def trim_thumbnails(cache):
        files = []
        for path in cache.glob('*.jpg'):
            try:
                st = path.stat(); files.append((st.st_mtime_ns, st.st_size, path))
            except OSError: pass
        size = sum(f[1] for f in files)
        for _, length, path in sorted(files):
            if size <= 512 * 1024 * 1024: break
            try: path.unlink(); size -= length
            except OSError: pass
