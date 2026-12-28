"""Incremental catalogue reconciliation. This module never changes physical files."""
from collections import defaultdict
from pathlib import Path
import os

from .catalogue import digest


def inspect(catalogue, root, max_hashes=200):
    if root not in catalogue.roots or not catalogue.roots[root].is_dir():
        raise OSError('Root is unavailable; reconciliation stopped.')
    with catalogue.connect() as db:
        old = {r['path_key']:dict(r) for r in db.execute(
            'SELECT id,path,path_key,sha256,size,mtime_ns,status FROM assets WHERE root=?', (root,))}
    seen, changes, new, pending = set(), [], [], []
    # A failed directory enumeration aborts the entire inspection.
    for relative, st in catalogue.discover_entries(root):
        key = relative.casefold()
        seen.add(key)
        previous = old.get(key)
        if previous and (previous['size'],previous['mtime_ns']) == (st.st_size,st.st_mtime_ns):
            continue
        pending.append((relative,st,previous))
    if len(pending)>max_hashes:
        raise ValueError(f'{len(pending)} files require hashing. Review the count before raising the hash limit.')
    for relative, st, previous in pending:
        path = catalogue.path(root, relative)
        sha = digest(path)
        after = path.stat()
        if (st.st_size,st.st_mtime_ns) != (after.st_size,after.st_mtime_ns):
            raise OSError('File changed during inspection: ' + relative)
        row = dict(path=relative,sha256=sha,size=st.st_size,mtime_ns=st.st_mtime_ns)
        if previous:
            changes.append(dict(row,kind='modified',id=previous['id'],previous_hash=previous['sha256']))
        else:
            new.append(row)
    if not catalogue.roots[root].is_dir():
        raise OSError('Root became unavailable; reconciliation stopped.')
    missing = [r for key,r in old.items() if key not in seen]
    by_hash = defaultdict(list)
    for row in missing:
        if row['sha256']: by_hash[row['sha256']].append(row)
    new_counts = defaultdict(int)
    for row in new: new_counts[row['sha256']] += 1
    matched = set()
    for row in new:
        matches = by_hash[row['sha256']]
        if len(matches)==1 and new_counts[row['sha256']]==1:
            previous = matches[0]; matched.add(previous['id'])
            changes.append(dict(row,kind='relocated',id=previous['id'],old_path=previous['path']))
        else:
            changes.append(dict(row,kind='new',ambiguous=bool(matches)))
    for row in missing:
        if row['id'] not in matched:
            changes.append(dict(kind='missing',id=row['id'],path=row['path']))
    return {'root':root,'unchanged':len(seen)-len(new)-sum(c['kind']=='modified' for c in changes),
            'changes':changes}


def apply(catalogue, plan):
    root = plan['root']
    if root not in catalogue.roots: raise ValueError('Unknown root.')
    results = []
    for row in plan['changes']:
        if not catalogue.roots[root].is_dir(): raise OSError('Root is unavailable.')
        kind = row['kind']
        if kind == 'missing':
            # Missing files remain in the catalogue. No deletion or mass status change.
            old = catalogue.get(row['id'])
            if old['root'] != root or old['path'] != row['path']:
                raise ValueError('Catalogue changed after inspection.')
            if not catalogue.path(root,row['path']).exists():
                catalogue.exception(row['id'], 'File is missing. Verify the share and source location.')
            results.append((row['id'],'review'))
            continue
        if kind not in ('new','modified','relocated'): raise ValueError('Unknown change.')
        path = catalogue.path(root,row['path'])
        st = path.stat()
        if (st.st_size,st.st_mtime_ns) != (row['size'],row['mtime_ns']) or digest(path) != row['sha256']:
            raise ValueError('Source changed after inspection: ' + row['path'])
        if kind == 'relocated':
            old = catalogue.get(row['id'])
            if old['root'] != root or old['path'] != row['old_path'] or old['sha256'] != row['sha256']:
                raise ValueError('Catalogue changed after inspection.')
            if catalogue.path(root,row['old_path']).exists(): raise ValueError('Original path still exists.')
            with catalogue.connect() as db:
                db.execute('UPDATE assets SET path=?,path_key=?,size=?,mtime_ns=? WHERE id=?',
                           (row['path'],row['path'].casefold(),row['size'],row['mtime_ns'],row['id']))
                catalogue.event(db,'relocated_externally',row['id'],{'before':row['old_path'],'after':row['path']})
            ident = row['id']
        else:
            ident = catalogue.index(root,row['path'])
            if kind == 'modified':
                if ident != row['id']: raise ValueError('Asset identity changed.')
                catalogue.exception(ident,'Source content changed. Review existing metadata.')
        results.append((ident,kind))
    return results
