"""Preserve the reviewed IRL record when copying an image into VRL."""
import base64
from datetime import datetime, timezone
import json


def payload(item, data, fields):
    if len(data) > 24 * 1024 * 1024:
        raise ValueError('VRL accepts images up to 24 MiB.')
    details = item.get('details') or {}
    origin = {'photograph':'photograph', 'ai-generated':'generated'}.get(details.get('origin'), 'other')
    # VRL reuse approval remains a separate operator decision.
    provenance = {'irl_asset_id':item['id'], 'sha256':item['sha256'], 'source_root':item['root'],
                  'source_path':item['path'], 'imported_at':datetime.now(timezone.utc).isoformat(),
                  'irl_metadata':{k:item.get(k) for k in ('title','description','tags','category','status','details')}}
    source = item.get('metadata') or {}
    if len(json.dumps(source, ensure_ascii=False)) < 50000:
        provenance['source_metadata'] = source
    else:
        provenance['source_metadata_note'] = 'Full metadata retained in the linked IRL record.'
    if len(json.dumps(provenance, ensure_ascii=False)) > 95000:
        raise ValueError('IRL metadata exceeds the VRL provenance limit. Review the source record.')
    return {'data':base64.b64encode(data).decode('ascii'), 'title':item['title'],
            'description':item['description'], 'tags':item['tags'], 'origin':origin,
            'purpose':'production', 'approved':False, 'expected_sha256':item['sha256'], 'provenance':provenance}
