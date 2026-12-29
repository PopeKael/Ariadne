"""Ariadne boundary for the independent IRL module and optional VRL import."""
import base64
import json
from urllib.parse import urlsplit

from irl import webapi


def import_vrl(item, data, fields):
    import vrl_bridge
    from irl.transfer import payload
    body = payload(item, data, fields)
    status, _, raw = vrl_bridge.request('/api/v1/assets', 'POST', json.dumps(body).encode(), 'application/json')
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
