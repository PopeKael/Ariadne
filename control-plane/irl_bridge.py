"""Ariadne boundary for the independent IRL module and optional VRL import."""
import base64
import json
from urllib.parse import urlsplit

from irl import webapi


def import_vrl(item, data, fields):
    import vrl_bridge
    from datetime import datetime, timezone
    if len(data) > 24 * 1024 * 1024:
        raise ValueError('VRL accepts images up to 24 MiB.')
    payload = {'data': base64.b64encode(data).decode('ascii'),
               'title': str(fields.get('title') or item['title'])[:200],
               'description': item['description'], 'tags': item['tags'],
               'origin': fields.get('origin') if fields.get('origin') in ('photograph', 'generated', 'other') else 'other',
               'purpose': 'production', 'approved': False,
               'expected_sha256': item['sha256'],
               'provenance': {'irl_asset_id': item['id'], 'sha256': item['sha256'],
                              'source_root': item['root'], 'source_path': item['path'],
                              'imported_at': datetime.now(timezone.utc).isoformat()}}
    source_metadata = item.get('metadata') or {}
    if len(json.dumps(source_metadata, ensure_ascii=False)) < 80000:
        payload['provenance']['source_metadata'] = source_metadata
    else:
        payload['provenance']['source_metadata_note'] = 'Full metadata retained in the linked IRL catalogue record.'
    status, _, raw = vrl_bridge.request('/api/v1/assets', 'POST', json.dumps(payload).encode(), 'application/json')
    result = json.loads(raw)
    if status == 409 and result.get('asset_id'):
        return {'id': result['asset_id'], 'duplicate': True}
    if status != 201:
        raise ValueError(result.get('error', 'VRL import failed.'))
    return result


def handle(handler, *, gpu_admission, model_activity):
    if not webapi.handles(urlsplit(handler.path).path):
        return False
    webapi.enable_host(gpu_admission=gpu_admission, model_activity=model_activity)
    return webapi.handle(handler, importer=import_vrl)
