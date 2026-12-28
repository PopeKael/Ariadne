"""Deterministic, configurable archive naming and routing."""
from datetime import date, datetime, timezone
from pathlib import Path
import json
import re
import unicodedata

DEFAULT_ROUTES = {
    'production thumbnail': 'YouTube Thumbnails',
    'overlay': 'Overlays',
    'screenshot': 'Screenshots',
    'graphic': 'Graphics',
    'document': 'Documents',
    'photograph': 'Photographs',
    'generated artwork': 'Generated Artwork',
}
RESERVED = re.compile(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', re.I)


def safe_component(value):
    text = unicodedata.normalize('NFKC', str(value)).strip().rstrip(' .')
    if not text or text in ('.', '..') or re.search(r'[<>:"/\\|?*\x00-\x1f]', text) or RESERVED.match(text):
        raise ValueError('Invalid archive directory name.')
    return text[:80].rstrip(' .')


def slug(value):
    # Matches the original PowerShell filer’s ASCII, lowercase, 70-character rule.
    text = unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-zA-Z0-9]+', '-', text).strip('-').lower()[:70].rstrip('-') or 'image'


def inferred_type(item):
    name = Path(item['path']).stem.casefold()
    if 'thumbnail' in name: return 'production thumbnail'
    if 'overlay' in name or 'garland' in name or 'frame' in name: return 'overlay'
    if item.get('category') == 'screenshots': return 'screenshot'
    if item.get('date_source') == 'capture': return 'photograph'
    return 'image'


def routes(data):
    config = Path(data) / 'filing-policy.json'
    custom = json.loads(config.read_text(encoding='utf-8')) if config.exists() else {}
    result = dict(DEFAULT_ROUTES)
    result.update(custom.get('types', {}))
    subjects = custom.get('subjects', {})
    for value in [*result.values(), *subjects.values()]: safe_component(value)
    return result, subjects


def proposal(catalogue, item, details=None):
    details = details or {}
    source = catalogue.path('inbox', item['path'])
    raw = item.get('image_date', '')
    provenance = item.get('date_source', 'unknown')
    dates = []
    exif_values = item.get('metadata',{}).get('exif_dates',{})
    if not exif_values:
        from PIL import Image
        from .source_metadata import exif_dates
        with Image.open(source) as image:
            exif = image.getexif()
            try: nested = exif.get_ifd(34665)
            except (KeyError, ValueError, TypeError, OSError): nested = {}
            exif_values = exif_dates(exif,nested)
    for label,value in exif_values.items():
        try: dates.append((datetime.fromisoformat(value).date(),label))
        except (ValueError,TypeError): pass
    if dates:
        day, label = min(dates)
        provenance = 'EXIF ' + label
    else:
        day = None
    try:
        if day is None: day = datetime.fromisoformat(raw).date()
    except (ValueError, TypeError):
        day = None
    if day is None or provenance not in ('capture', 'filename') and not provenance.startswith('EXIF '):
        # The PowerShell filer falls back to creation time. On Windows st_ctime
        # is creation time; elsewhere use the recorded filesystem date.
        if source.exists() and __import__('os').name == 'nt':
            day = datetime.fromtimestamp(source.stat().st_ctime).date()
            provenance = 'creation (inferred)'
        else:
            provenance = 'filesystem (inferred)'
    if day is None: raise ValueError('A valid image date is required.')
    type_name = details.get('asset_type') or inferred_type(item)
    primary = item.get('category', '').split('/')[0].strip()
    types, subjects = routes(catalogue.data)
    folder = types.get(type_name) or subjects.get(primary) or (primary.title() if primary and primary != 'other' else 'Other')
    folder = safe_component(folder)
    original = source.name
    dated = re.match(r'^(\d{4}-\d{2}-\d{2})[-_ ]', original)
    valid_dated = False
    if dated:
        try: date.fromisoformat(dated[1]); valid_dated = True
        except ValueError: pass
    from .semantic import assess_title
    title = item.get('title') or source.stem
    if assess_title(title, type_name) == 'meaningful':
        base = day.isoformat() + '-' + slug(title)
        # Avoid repeating the date when it is already part of an approved title.
        if str(title).startswith(day.isoformat()):
            base = day.isoformat() + '-' + slug(str(title)[10:].lstrip(' -_'))
    elif valid_dated:
        base = day.isoformat() + source.stem[10:]
        # Existing meaningful dated names are retained when Windows-safe.
        if re.search(r'[<>:"/\\|?*\x00-\x1f]', base) or RESERVED.match(base) or base.endswith((' ', '.')):
            base = day.isoformat() + '-' + slug(base[11:])
    else:
        base = day.isoformat() + '-' + slug(title)
    ext = source.suffix.lower()
    if not re.fullmatch(r'\.[a-z0-9]{1,8}', ext): raise ValueError('Invalid image extension.')
    relative = f'{folder}/{day.year}/{base}{ext}'
    if len(str(catalogue.roots['archive'] / relative)) > 240:
        base = day.isoformat() + '-' + slug(base[11:])[:40]
        relative = f'{folder}/{day.year}/{base}{ext}'
    if len(str(catalogue.roots['archive'] / relative)) > 240:
        raise ValueError('Archive path is too long.')
    return {'relative': relative, 'filename': Path(relative).name, 'date': day.isoformat(),
            'date_source': provenance, 'asset_type': type_name, 'primary_category': primary}
