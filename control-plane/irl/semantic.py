"""Title assessment and operator-reviewed semantic proposals."""
import json
from pathlib import Path
import re

FIELDS = ('title','description','tags','category','subcategory','asset_type',
          'secondary_categories','collections','entities','origin')
DEFAULTS = {
    'minimum_description': 20, 'minimum_confidence': 0.9,
    'description_exempt_types': ['overlay','production thumbnail'],
}


def assess_title(title, asset_type='image'):
    value = str(title or '').strip()
    if not value: return 'missing'
    if re.fullmatch(r'(?:IMG|DSC|PXL|DSCF|DCIM|S)[_ -]*\d[\d_ -]*', value, re.I):
        return 'camera'
    if re.fullmatch(r'[\d_ .:-]+', value): return 'timestamp'
    # Preserve established identifiers for production assets.
    if asset_type in ('overlay','production thumbnail') and re.fullmatch(r'[a-z][a-z0-9_-]*\d[a-z0-9_-]*', value, re.I):
        return 'meaningful'
    if re.fullmatch(r'(?:image|photo|picture|pic|screenshot|scan|untitled|dashboard|document|file|image file)(?:[ _-]*\d+)?', value, re.I):
        return 'generic'
    return 'meaningful'


def quality(item, data):
    config = dict(DEFAULTS)
    file = Path(data) / 'semantic-quality.json'
    if file.exists(): config.update(json.loads(file.read_text(encoding='utf-8')))
    details = item.get('details') or {}
    kind = details.get('asset_type', 'image')
    issues = []
    if assess_title(item.get('title'), kind) != 'meaningful': issues.append('Descriptive title required')
    rule = config.get('types', {}).get(kind, {})
    if rule.get('exempt', False): return []
    minimum = int(rule.get('minimum_description', config['minimum_description']))
    if kind not in config['description_exempt_types'] and len(str(item.get('description','')).strip()) < minimum:
        issues.append('Description needs review')
    if not item.get('category'): issues.append('Classification required')
    suggestion = item.get('suggestion') or {}
    confidence = suggestion.get('confidence')
    uncertainty = str(suggestion.get('uncertainty') or '').strip().lower().rstrip('.')
    if (item.get('status') != 'reviewed' and not rule.get('allow_uncertain', False)
            and (uncertainty not in ('','none','no uncertainty','clear')
                 or str(item.get('category','')).split('/')[0] == 'other')):
        issues.append('Unresolved uncertainty requires review')
    if (item.get('status') != 'reviewed' and not rule.get('allow_uncertain', False)
            and (confidence is None or float(confidence) < float(rule.get('minimum_confidence',config['minimum_confidence'])))):
        issues.append('Classification uncertainty requires review')
    return issues


def quality_findings(item, data):
    """Separate the same review concerns from hard blockers used by Inbox."""
    concerns, blocking = [], []
    for issue in quality(item, data):
        (concerns if issue in ('Unresolved uncertainty requires review',
                               'Classification uncertainty requires review') else blocking).append(issue)
    return blocking, concerns


def snapshot(item):
    d = item.get('details') or {}
    category, _, sub = str(item.get('category','')).partition('/')
    return {'title':item.get('title',''), 'description':item.get('description',''),
            'tags':item.get('tags',[]), 'category':category, 'subcategory':sub,
            **{k:d.get(k, [] if k in ('secondary_categories','collections','entities') else '')
               for k in ('asset_type','secondary_categories','collections','entities','origin')}}


def placeholder_title(item):
    """A filename-derived title can be replaced by a saved descriptive suggestion."""
    from .filing_policy import machine_name
    title = str(item.get('title') or '')
    provenance = (item.get('details') or {}).get('field_provenance', {}).get('title', {})
    return (title == Path(item.get('path') or '').stem and machine_name(title)
            and provenance.get('authority') != 'operator_approved')


def proposal(result, item):
    from .catalogue import ASSET_TYPES, ORIGINS, SUBJECTS, clean_text
    def string(v, n=300): return clean_text(v)[:n] if isinstance(v,str) else ''
    def array(v):
        return list(dict.fromkeys(string(x,100) for x in v[:50] if string(x,100))) if isinstance(v,list) else []
    current = snapshot(item)
    values = {'title':string(result.get('short_name')), 'description':string(result.get('description'),8000),
              'tags':array(result.get('tags')), 'category':string(result.get('category')).lower(),
              'subcategory':string(result.get('subcategory'),80).replace('/','-'),
              'asset_type':string(result.get('asset_type')),
              **{k:array(result.get(k)) for k in ('secondary_categories','collections','entities')},
              'origin':string(result.get('origin'))}
    if values['category'] not in SUBJECTS: values.pop('category')
    if values['asset_type'] not in ASSET_TYPES: values.pop('asset_type')
    if values['origin'] not in ORIGINS or values['origin']=='unknown': values.pop('origin')
    # Visual appearance cannot establish identity or confirmed origin.
    values.pop('entities', None)
    values = {k:v for k,v in values.items() if v}
    conflicts = [k for k,v in values.items() if current.get(k) and current[k] != v
                 and not (k=='title' and assess_title(current[k], current.get('asset_type')) != 'meaningful')
                 and not (k=='title' and placeholder_title(item))
                 and not (k=='origin' and current[k]=='unknown')
                 and not (k=='asset_type' and current[k]=='image')]
    if assess_title(values.get('title')) != 'meaningful': values.pop('title', None)
    return {'values':values, 'conflicts':[k for k in conflicts if k in values],
            'origin_evidence':string(result.get('origin_evidence'),1000),
            'uncertainty':string(result.get('uncertainty'),1000),
            'confidence':result.get('confidence'), 'baseline':current}


def approved_fields(item, proposal, fields):
    if not isinstance(fields,list) or not fields or any(k not in FIELDS for k in fields):
        raise ValueError('Select valid suggestions.')
    current = snapshot(item)
    values = proposal['values']
    if any(k not in values or current.get(k) != proposal['baseline'].get(k) for k in fields):
        raise ValueError('Catalogue information changed. Generate fresh suggestions before accepting.')
    out, details = {}, dict(item.get('details') or {})
    for k in fields:
        if k in ('title','description','tags'): out[k] = values[k]
        elif k not in ('category','subcategory'): details[k] = values[k]
    if 'origin' in fields:
        details['origin_basis'] = 'inferred'
        details['origin_evidence'] = proposal.get('origin_evidence','')
    if 'category' in fields or 'subcategory' in fields:
        primary = values['category'] if 'category' in fields else current['category']
        sub = values['subcategory'] if 'subcategory' in fields else current['subcategory']
        out['category'] = primary + ('/' + sub if primary and sub else '')
    if details: out['details'] = details
    # Individual field approval does not approve the entire catalogue record.
    out['status'] = item.get('status', 'needs_review')
    return out
