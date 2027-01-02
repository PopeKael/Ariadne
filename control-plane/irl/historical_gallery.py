"""Read-optimised historical gallery snapshots, independent of filing writes."""
import gzip
import json
import os
from pathlib import Path
import threading
import time
import uuid
from .diagnostics import event

_lock = threading.Lock()
_snapshots = {}


def _cache_path(cat):
    return Path(cat.db).with_name('historical-gallery-v1.json.gz')


def _save(cat, data):
    path = _cache_path(cat)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        payload = dict(version=1, database=str(Path(cat.db).resolve()), saved_at=time.time(),
                       base_age=max(0, time.monotonic()-data['base_at']),
                       assets=data['assets'], links=data['links'], history=data['history'])
        with gzip.open(temporary, 'wt', encoding='utf-8', compresslevel=3) as stream:
            json.dump(payload, stream, separators=(',', ':'))
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _load(cat):
    try:
        with gzip.open(_cache_path(cat), 'rt', encoding='utf-8') as stream:
            data = json.load(stream)
        if data['version'] != 1 or data['database'] != str(Path(cat.db).resolve()):
            return None
        now = time.monotonic()
        age = max(0, time.time()-data['saved_at'])
        return dict(assets=data['assets'], links=data['links'], history=data['history'],
                    base_at=now-data['base_age']-age, refreshed_at=now)
    except (OSError, ValueError, KeyError, TypeError, EOFError):
        return None


def _read(cat, previous=None):
    now = time.monotonic()
    with cat.connect() as db:
        if previous is None or now - previous['base_at'] >= 300:
            # Sequential table scan avoids a random lookup for each candidate
            # in the date index, and avoids evaluating asset_lifecycle views.
            assets = [dict(r) for r in db.execute("""
              SELECT id,root,path,path_key,title,format,width,height,status,image_date,
                date_source,created,category,
                coalesce(nullif(sha256,''),cast(mtime_ns as text)) cache_version
              FROM assets NOT INDEXED WHERE root='archive'
                AND instr(path,'/')=0 AND instr(path,char(92))=0
            """)]
            links = dict(db.execute("SELECT source_id,target_id FROM asset_links WHERE relation='filed_as'"))
            base_at = now
        else:
            assets, links, base_at = previous['assets'], previous['links'], previous['base_at']
        history = {r['path_key']: (r['state'], r['error']) for r in db.execute(
            'SELECT path_key,state,error FROM historical_items')}
    return dict(assets=assets, links=links, history=history, base_at=base_at,
                refreshed_at=time.monotonic())


def _refresh(cat, key, previous):
    try:
        snapshot = _read(cat, previous)
        with _lock:
            _snapshots[key]['snapshot'] = snapshot
            saved_at = _snapshots[key].get('saved_at', 0)
        if previous is None or time.monotonic() - saved_at >= 300:
            try:
                _save(cat, snapshot)
                with _lock:
                    _snapshots[key]['saved_at'] = time.monotonic()
            except OSError as exc:
                event('gallery-cache-save-error', error=type(exc).__name__)
    except Exception as exc:
        event('gallery-cache-build-error', error=type(exc).__name__)
        raise
    finally:
        with _lock:
            _snapshots[key]['building'] = False


def snapshot(cat):
    key = str(cat.db)
    with _lock:
        entry = _snapshots.setdefault(key, {'snapshot': None, 'building': False})
        current = entry['snapshot']
        if current is not None:
            if not entry['building'] and time.monotonic() - current['refreshed_at'] >= 10:
                entry['building'] = True
                def refresh():
                    try:
                        _refresh(cat, key, current)
                    except Exception:
                        # Keep the last good snapshot and retry on a later read.
                        pass
                threading.Thread(target=refresh, daemon=True, name='irl-gallery-refresh').start()
            return current
        if entry['building']:
            return None
        entry['building'] = True
    # Loading a prepared snapshot is independent of the expensive catalogue
    # scan. A cold scan runs in the background and never holds the HTTP request.
    cached = _load(cat)
    if cached is not None:
        with _lock:
            entry['snapshot'] = cached
            entry['building'] = False
            entry['saved_at'] = time.monotonic()
        return cached
    def build():
        try:
            _refresh(cat, key, None)
        except Exception:
            pass
    threading.Thread(target=build, daemon=True, name='irl-gallery-build').start()
    return None


def search(cat, *, offset, limit, sort, category='', historical_state='', reappeared=()):
    if historical_state not in ('', 'pending', 'exception', 'failure'):
        raise ValueError('Invalid historical state.')
    data = snapshot(cat)
    if data is None:
        return None
    reappeared = set(reappeared)
    rows = []
    for asset in data['assets']:
        key = asset['path_key']
        state, error = data['history'].get(key, ('', ''))
        if state == 'filed':
            if key not in reappeared:
                continue
            state = 'reappeared'
        if historical_state == 'pending' and state not in ('', 'pending'):
            continue
        if historical_state == 'exception' and state not in ('exception', 'reappeared'):
            continue
        if historical_state == 'failure' and state != 'failure':
            continue
        if category and not (asset['category'] == category or
                             (asset['category'] or '').startswith(category + '/')):
            continue
        rows.append((asset, state, error))
    rows.sort(key=lambda r: (r[0]['image_date'] is not None, r[0]['image_date'] or '', r[0]['id']),
              reverse=sort == 'newest')
    size = min(100, max(1, limit))
    start = max(0, offset)
    items = []
    for asset, state, error in rows[start:start + size]:
        item = {k: v for k, v in asset.items() if k not in ('path', 'path_key', 'category')}
        item.update(filename=asset['path'].replace('\\', '/').rsplit('/', 1)[-1],
                    lifecycle=None, linked_asset=data['links'].get(asset['id']),
                    historical_state=state or None, historical_error=error or None)
        items.append(item)
    return {'items': items, 'total': None, 'has_more': start + size < len(rows),
            'snapshot_refreshing': time.monotonic() - data['refreshed_at'] >= 10}
