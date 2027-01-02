"""HTTP adapter shared by the Ariadne control plane and isolated test server."""
import json
from functools import partial
from contextlib import nullcontext
import mimetypes
import os
from pathlib import Path
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit
from reference_viewer import resource
from operation_state import registry

from .catalogue import Catalogue, measure, performance_metrics
from .jobs import Jobs
from .filing import plan_asset
from .diagnostics import event as diagnostic, stage, request_trace

WEB = Path(__file__).with_name('web')
_instance = None
_lock = threading.Lock()
_host_classifier = None
ID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'


def enable_host(*, gpu_admission, model_activity):
    global _host_classifier
    from .ariadne_ai import classify
    _host_classifier = partial(classify, gpu_admission=gpu_admission, model_activity=model_activity)


def configure(data, roots, classifier=None, allow_writes=False, allow_cleanup=False):
    """Set an isolated instance before serving. Existing workers are stopped."""
    global _instance
    with _lock:
        if _instance:
            _instance[1].close()
        catalogue = Catalogue(data, roots)
        _instance = catalogue, Jobs(catalogue, classifier, allow_writes, allow_cleanup)
    return _instance


def instance():
    global _instance
    waiting = time.perf_counter()
    with _lock:
        if _instance is None:
            diagnostic('stage', stage='instance.lock_wait', elapsed_ms=round((time.perf_counter()-waiting)*1000,2))
            with stage('instance.initialize'):
                return _create_instance()
        elif (time.perf_counter()-waiting) > .25:
            diagnostic('stage', stage='instance.lock_wait', elapsed_ms=round((time.perf_counter()-waiting)*1000,2))
        return _instance


def _create_instance():
    global _instance
    with stage('instance.configuration'):
        config_path = os.environ.get('ARIADNE_IRL_CONFIG')
        default_data = Path('D:/AriadneData/irl') if os.name == 'nt' and Path('D:/').exists() else Path.home() / 'AriadneData' / 'irl'
        if not config_path:
            candidate = Path(os.environ.get('ARIADNE_IRL_DATA') or default_data) / 'config.json'
            config_path = str(candidate) if candidate.is_file() else None
        config = json.loads(Path(config_path).read_text(encoding='utf-8')) if config_path else {}
        data = config.get('data') or os.environ.get('ARIADNE_IRL_DATA') or str(default_data)
        roots = config.get('roots', {})
        classifier = _host_classifier
    with stage('instance.catalogue'):
        cat = Catalogue(data, roots)
    with stage('instance.jobs'):
        _instance = cat, Jobs(cat, classifier, config.get('allow_archive_writes') is True,
                                  config.get('allow_inbox_cleanup') is True,
                                  allow_unattended=config.get('allow_unattended') is True)
    return _instance


def handles(path):
    return path in ('/image-reference-library', '/irl-ui.js', '/irl-ui.css', '/reference-viewer.js', '/reference-viewer.css', '/visual-reference-library/discover') or path.startswith('/irl/api/v1/')


def operation_rows(cat):
    rows = registry.snapshot('irl')
    ids = [r['id'].removeprefix('irl:') for r in rows]
    with cat.connect() as db:
        jobs = ({r['id']:(r['updated'],r['state']) for r in db.execute(
            'SELECT id,updated,state FROM jobs WHERE id IN (' + ','.join('?' for _ in ids) + ')', ids)}
            if ids else {})
    for row in rows:
        ident = row['id'].removeprefix('irl:')
        row['ack_token'] = str(jobs[ident]) if ident in jobs else str(row['updated'])
    return rows


def dispatch(method, url, body=None, importer=None):
    started = time.perf_counter()
    path = urlsplit(url).path
    kind = ('thumbnail' if path.endswith('/thumbnail') else
            'historical-stop' if method == 'POST' and re.fullmatch(rf'/irl/api/v1/historical/{ID}/stop', path) else
            'filing-plan' if path.endswith('/filing-plan') else
            'assets' if path == '/irl/api/v1/assets' else
            'page' if path == '/image-reference-library' else 'other')
    traced = kind in ('assets', 'filing-plan', 'page', 'historical-stop')
    with request_trace() if traced else nullcontext():
        if traced:
            query = parse_qs(urlsplit(url).query) if kind == 'assets' else {}
            # Only numeric paging and mode flags are recorded, never search text.
            flags = {k: int(v[0]) for k, v in query.items()
                     if k in ('offset','limit','quick','historical') and v[0].isdigit() and len(v[0]) < 10}
            diagnostic('request-start', kind=kind, method=method, paging=flags)
        try:
            result = _dispatch(method, url, body, importer)
            if traced: diagnostic('request-finish', kind=kind, status=result[0],
                                  elapsed_ms=round((time.perf_counter()-started)*1000, 2))
            return result
        except Exception as exc:
            if traced: diagnostic('request-error', kind=kind, error=type(exc).__name__,
                                  elapsed_ms=round((time.perf_counter()-started)*1000, 2))
            raise
        finally:
            measure('api_' + kind, started)


def _dispatch(method, url, body=None, importer=None):
    parsed = urlsplit(url); path = parsed.path; query = parse_qs(parsed.query)
    get = lambda key, default='': query.get(key, [default])[0]
    if method == 'GET' and path in ('/reference-viewer.js', '/reference-viewer.css'):
        mime, data = resource(path[1:])
        return 200, mime, data
    if method == 'GET' and path in ('/image-reference-library', '/visual-reference-library/discover'):
        return 200, 'text/html; charset=utf-8', (WEB / 'index_v4.html').read_bytes()
    if method == 'GET' and path in ('/irl-ui.js', '/irl-ui.css'):
        name = 'app_v4.js' if path.endswith('.js') else 'style_v4.css'
        return 200, ('text/javascript' if name.endswith('.js') else 'text/css') + '; charset=utf-8', (WEB / name).read_bytes()
    cat, jobs = instance()
    body = body or {}
    result = None
    if method == 'GET' and path == '/irl/api/v1/info':
        result = {'readiness_version':4, 'roots': list(cat.roots), 'classification': jobs.classifier is not None, 'filing': jobs.allow_writes,
                  'cleanup': jobs.allow_cleanup, 'unattended':jobs.allow_unattended,
                  'historical': bool(jobs.allow_writes and jobs.classifier and 'archive' in cat.roots)}
    elif method == 'GET' and path == '/irl/api/v1/historical/next':
        from .historical import next_review
        result = {'next':next_review(cat, get('after')[:300])}
    elif method == 'GET' and path == '/irl/api/v1/historical/status':
        from .historical import job_status
        result = {'job':job_status(cat)}
    elif method == 'GET' and path == '/irl/api/v1/historical':
        from .historical import inventory
        result = (inventory(cat,int(get('offset','0')),int(get('limit','40')),get('refresh')=='1')
                  if jobs.ready.is_set() else {'scanning':True,'stage':'Preparing historical queue'})
    elif method == 'POST' and path == '/irl/api/v1/historical/start':
        from .historical import start
        result = start(jobs,confirmed=body.get('confirmed') is True,full=body.get('full') is True,
                       limit=body.get('limit',10),names=body.get('names'),recover=body.get('recover') is True,
                       recover_all=body.get('recover_all') is True)
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/historical/({ID})/(stop|resume|accept)',path)):
        from .historical import action, accept
        result = (accept(cat,m[1],body.get('confirmed') is True) if m[2]=='accept' else
                  action(jobs,m[1],m[2],body.get('confirmed') is True))
    elif method == 'POST' and path == '/irl/api/v1/historical/retry':
        from .historical import retry
        result = retry(cat,body.get('name'),body.get('confirmed') is True)
    elif method == 'GET' and path == '/irl/api/v1/metrics':
        result = performance_metrics()
    elif method == 'GET' and path == '/irl/api/v1/assets':
        historical = get('historical') == '1'
        quick = get('quick') == '1'
        from .historical import reappeared_names
        # Browsing uses the local catalogue. Root discovery runs independently
        # through the historical status endpoint and is never a SQL name list.
        sort = get('sort', 'newest')
        names = reappeared_names(cat, cached_only=quick) if historical else ()
        if (historical and quick and get('root') == 'archive' and get('compact') == '1'
                and sort in ('oldest', 'newest') and not any(get(k) for k in
                ('q', 'status', 'asset_type', 'origin'))):
            from .historical_gallery import search
            result = search(cat, offset=int(get('offset', '0')), limit=int(get('limit', '40')),
                            sort=sort, category=get('category'),
                            historical_state=get('historical_state'), reappeared=names)
            if result is None:
                return 503, 'application/json', {'error': 'Historical gallery snapshot is being prepared.'}
        else:
            result = cat.search(get('q'), get('root'), get('status'), get('category'), int(get('offset', '0')), int(get('limit', '40')), sort, get('compact') == '1', get('asset_type'), get('origin'), None, historical, get('historical_state'), names, quick=quick)
    elif method == 'GET' and path == '/irl/api/v1/taxonomy':
        result = cat.taxonomy()
    elif method == 'POST' and path == '/irl/api/v1/taxonomy':
        result = cat.taxonomy(body.get('subject'), body.get('enabled'))
    elif method == 'GET' and path == '/irl/api/v1/pending-batch':
        from .pending import discover
        result = discover(cat)
    elif method == 'POST' and path == '/irl/api/v1/pending-batch/prepare':
        from .pending import start
        result = start(cat)
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/pending-batch/({ID})/({ID})/status', path)):
        from .pending import status
        result = status(m[1],m[2])
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/pending-batch/({ID})/({ID})/items', path)):
        from .pending import page
        result = page(m[1],m[2],get('offset','0'))
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/pending-batch/({ID})/approve-and-file', path)):
        from .pending import submit
        result = submit(cat,jobs,m[1],body.get('authorization'),body.get('confirmed'))
    elif method == 'GET' and path == '/irl/api/v1/batches':
        from .batches import list_batches
        result = list_batches(cat)
    elif method == 'POST' and path == '/irl/api/v1/batches':
        from .batches import create
        result = create(cat,body.get('ids'))
    elif method == 'POST' and path == '/irl/api/v1/selection-state':
        from .batches import selection_state
        result = selection_state(cat,body.get('ids'))
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})', path)):
        from .batches import results
        result = results(cat,m[1])
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})/prepare', path)):
        from .batches import prepare
        result = prepare(cat,m[1])
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})/prepare-start', path)):
        from .preparation import start
        result = start(cat,m[1])
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})/preparations/({ID})', path)):
        from .preparation import status
        result = status(m[1],m[2])
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})/plan/({ID})', path)):
        from .batches import members, describe
        _, ids, deferred = members(cat,m[1])
        if m[2] not in ids or m[2] in deferred: raise ValueError('Image is outside the active batch.')
        entry = describe(cat,m[2])
        if entry['blocking']: raise ValueError('; '.join(entry['blocking']))
        item = dict(cat.get(m[2]), **entry['fields'])
        try: reserved = json.loads(get('avoid','[]'))
        except (ValueError, TypeError): raise ValueError('Invalid reserved destinations.')
        if not isinstance(reserved,list) or len(reserved)>10000 or any(not isinstance(x,str) for x in reserved):
            raise ValueError('Invalid reserved destinations.')
        result = dict(plan_asset(cat,m[2],item_override=item,reserved=set(reserved)), token=entry['token'], sha256=item['sha256'])
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})/defer', path)):
        from .batches import defer
        result = defer(cat,m[1],body.get('ids'),body.get('deferred'))
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/batches/({ID})/approve-and-file', path)):
        from .batches import approve, consume_authorization
        if not jobs.allow_writes: raise ValueError('Archive writes are disabled.')
        entries = body.get('entries')
        if not isinstance(entries,list): raise ValueError('Select eligible images.')
        destinations = {e['id']:e.get('destination') for e in entries}
        from .filing_policy import validate_filename
        from pathlib import PurePosixPath
        for relative in destinations.values():
            if not isinstance(relative,str) or '\\' in relative: raise ValueError('A validated destination is required.')
            validate_filename(PurePosixPath(relative).name)
            cat.path('archive',relative)
        if body.get('confirmed') is not True: raise ValueError('Explicit filing approval is required.')
        consume_authorization(m[1],entries,body.get('authorization'))
        ids = approve(cat,m[1],entries)
        try:
            result = {'approved':ids,'job':jobs.submit('file',ids=ids,destinations=destinations)}
        except (ValueError, OSError) as exc:
            result = {'approved':ids,'job':None,'error':'Approved, but filing could not be queued: '+str(exc)}
    elif method == 'GET' and path == '/irl/api/v1/summary':
        result = cat.workflow()
    elif method == 'GET' and path == '/irl/api/v1/exceptions':
        with cat.connect() as db:
            result = [dict(r) for r in db.execute('SELECT asset_id,reason,updated FROM exceptions WHERE resolved=0 ORDER BY updated DESC LIMIT 100')]
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/exceptions/({ID})/resolve', path)):
        with cat.connect() as db:
            db.execute('UPDATE exceptions SET resolved=1 WHERE asset_id=?', (m[1],))
        result = {'ok':True}
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/filing-plan', path)):
        result = plan_asset(cat, m[1], preview=True)
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})(?:/(thumbnail|content|original))?', path)):
        ident, part = m.groups()
        if part == 'thumbnail': return 200, 'image/jpeg', cat.thumbnail(ident)
        if part == 'original':
            mime, data = cat.original(ident)
            return 200, mime, data
        if part == 'content':
            p = cat.content(ident)
            return 200, mimetypes.guess_type(p.name)[0] or 'application/octet-stream', p.read_bytes()
        result = cat.get(ident)
        if result['root']=='archive':
            from .historical import recovery_for_asset, review_issues
            result['historical_recovery'] = recovery_for_asset(jobs, ident)
            if result['historical_recovery']:
                result['historical_recovery']['issues'] = review_issues(cat, result)
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/historical-review-check',path)):
        from .historical import recovery_for_asset, review_draft_issues
        if not recovery_for_asset(jobs,m[1]): raise ValueError('No outstanding historical review.')
        result = {'issues':review_draft_issues(cat,m[1],body)}
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/historical-recover', path)):
        from .historical import recover_asset
        result = recover_asset(jobs, m[1], confirmed=body.get('confirmed') is True)
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/review', path)):
        from .historical import recovery_for_asset, review_draft_issues
        if body.get('status','reviewed')=='reviewed' and recovery_for_asset(jobs,m[1]):
            issues = review_draft_issues(cat,m[1],body)
            if issues: raise ValueError(' '.join(i['message'] for i in issues))
        result = cat.review(m[1], body)
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/enrich', path)):
        result = {'id':jobs.submit('enrich', ids=[m[1]])}
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/enrichment/accept', path)):
        result = cat.accept_enrichment(m[1], body.get('id'), body.get('fields'))
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/undo-review', path)):
        result = cat.undo_review(m[1])
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/inspect-provenance', path)):
        result = cat.inspect_provenance(m[1])
    elif method == 'GET' and path == '/irl/api/v1/operations':
        with cat.connect() as db:
            count = db.execute("""SELECT count(*) FROM assets a JOIN asset_lifecycle w ON w.id=a.id
                WHERE a.root='inbox' AND w.state<>'filed'""").fetchone()[0]
            ack = {r[0]:r[1] for r in db.execute('SELECT operation_id,revision FROM acknowledgements')}
        result = {'items': [r for r in operation_rows(cat) if str(ack.get(r['id'])) != r['ack_token']], 'inbox_total': count}
    elif method == 'POST' and path == '/irl/api/v1/acknowledge':
        row = next((r for r in operation_rows(cat) if r['id']==body.get('id')), None)
        if not row or row['state'] not in ('warning','error') or row['ack_token'] != body.get('token'):
            raise ValueError('Operation changed. Refresh before dismissing.')
        from .catalogue import stamp
        with cat.connect() as db:
            db.execute('INSERT OR REPLACE INTO acknowledgements VALUES(?,?,?)', (row['id'],row['ack_token'],stamp()))
        result = {'ok':True}
    elif method == 'GET' and path == '/irl/api/v1/jobs':
        result = jobs.list()
    elif method == 'GET' and (m := re.fullmatch(rf'/irl/api/v1/jobs/({ID})', path)):
        result = jobs.detail(m[1])
    elif method == 'POST' and path == '/irl/api/v1/jobs':
        if body.get('kind') in ('file','cleanup'):
            raise ValueError('Use the prepared filing action. Recovery requires a verified journal.')
        result = {'id': jobs.submit(body.get('kind'), body.get('root', ''), body.get('ids'), body.get('mode', 'assisted'), body.get('rules'), body.get('batch_size'))}
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/jobs/({ID})/(pause|resume|cancel|retry)', path)):
        jobs.action(m[1], m[2]); result = {'ok': True}
    elif method == 'GET' and path == '/irl/api/v1/transfers':
        with cat.connect() as db:
            result = [dict(json.loads(r['detail']), receipt_id=r['seq'], created=r['created'], asset=r['asset_id'])
                      for r in db.execute("""SELECT e.seq,e.asset_id,e.detail,e.created FROM events e
                          LEFT JOIN acknowledgements a ON a.operation_id='vrl-transfer:' || e.seq AND a.revision='1'
                          WHERE e.action='vrl_transferred' AND a.operation_id IS NULL ORDER BY e.seq DESC""")]
    elif method == 'POST' and (m := re.fullmatch(r'/irl/api/v1/transfers/([1-9][0-9]{0,17})/dismiss', path)):
        from .catalogue import stamp
        with cat.connect() as db:
            if not db.execute("SELECT 1 FROM events WHERE seq=? AND action='vrl_transferred'", (m[1],)).fetchone():
                raise ValueError('Transfer notification not found.')
            db.execute('INSERT OR IGNORE INTO acknowledgements VALUES(?,?,?)',
                       ('vrl-transfer:' + m[1], '1', stamp()))
        result = {'ok':True}
    elif method == 'POST' and (m := re.fullmatch(rf'/irl/api/v1/assets/({ID})/import', path)):
        if importer is None: raise ValueError('VRL integration is unavailable.')
        p = cat.content(m[1]); item = cat.get(m[1])
        if p.stat().st_size > 24 * 1024 * 1024: raise ValueError('VRL accepts images up to 24 MiB.')
        from operation_state import operation
        with operation('irl', 'IRL to VRL transfer', 'Verifying and copying image'):
            cat.inspect_provenance(m[1]); item = cat.get(m[1])
            result = importer(item, p.read_bytes(), body)
            with cat.connect() as db:
                cat.event(db, 'vrl_transferred', m[1], {'vrl_id':result['id'], 'duplicate':bool(result.get('duplicate')),
                          'title':item['title']})
    else:
        return 404, 'application/json', {'error': 'Route not found.'}
    return 200, 'application/json; charset=utf-8', result


def handle(handler, importer=None):
    if not handles(urlsplit(handler.path).path): return False
    try:
        method = handler.command
        body = None
        if handler.headers.get('Sec-Fetch-Site') == 'cross-site':
            handler.send_json({'error': 'Cross-site request denied.'}, 403); return True
        if method != 'GET':
            # Ariadne supplies its trusted-origin check for all writes.
            if not handler._camera_request_origin_is_trusted(require_origin=True):
                handler.send_json({'error': 'Untrusted request.'}, 403); return True
            if handler.headers.get_content_type() != 'application/json': raise ValueError('JSON required.')
            length = int(handler.headers.get('Content-Length', '0'))
            if not 0 < length <= 1024 * 1024: raise ValueError('Invalid request size.')
            body = json.loads(handler.rfile.read(length))
            if not isinstance(body, dict): raise ValueError('JSON object required.')
        status, mime, data = dispatch(method, handler.path, body, importer)
        if isinstance(data, bytes) and urlsplit(handler.path).path.endswith('/thumbnail'):
            # Versioned URLs permit browser reuse. The unversioned review URL
            # remains revalidated when the catalogue changes.
            versioned = 'v' in parse_qs(urlsplit(handler.path).query)
            handler.send_response(status)
            handler.send_header('Content-Type', mime)
            handler.send_header('Content-Length', str(len(data)))
            handler.send_header('Cache-Control', 'private, max-age=86400, immutable' if versioned else 'no-cache')
            handler.end_headers()
            handler.wfile.write(data)
        elif isinstance(data, bytes): handler.send_bytes(data, mime, status)
        else: handler.send_json(data, status)
    except (ValueError, TypeError) as exc:
        handler.send_json({'error': str(exc)}, 400)
    except KeyError as exc:
        handler.send_json({'error': str(exc)}, 404)
    except OSError:
        handler.send_json({'error': 'Source or catalogue storage unavailable.'}, 503)
    return True
