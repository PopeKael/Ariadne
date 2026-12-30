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
UUID = re.compile(r'(?i)(?<![a-z0-9])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![a-z0-9])')
STAMP = re.compile(r'(?i)\d{8}T\d{6}\d*Z?|\d{4}[-_]\d{2}[-_]\d{2}(?:[T_ ]\d{2}[-_:]\d{2}[-_:]\d{2}(?:\.\d+)?Z?)?|\d{2}[-_]\d{2}[-_]\d{4}')
HEX = re.compile(r'(?i)(?<![a-z0-9])[0-9a-f]{8,64}(?![a-z0-9])')
GENERATED = re.compile(r'(?i)^\s*ariadne[-_](?:image|video|render|output)(?:[-_]|$)')


def functional_state_name(value):
    match = re.fullmatch(r'(?i)ariadne[ _-]+([a-z]+(?:[ _-]+[a-z]+)*)[ _-]+cromakey', str(value or '').strip())
    if not match: return ''
    return 'Ariadne ' + ' '.join(re.split(r'[ _-]+',match[1])).title() + ' Cromakey'


def clean_description(value):
    text = str(value or '')
    text = UUID.sub(' ', text)
    text = STAMP.sub(' ', text)
    text = HEX.sub(' ', text)
    text = GENERATED.sub(' ', text)
    text = re.sub(r'(?i)^\s*ariadne[-_]+', '', text)
    return re.sub(r'\s+', ' ', re.sub(r'[_-]+', ' ', text)).strip(' .-_')


def machine_name(value):
    text = str(value or '').strip()
    if functional_state_name(text): return False
    return bool(GENERATED.match(text) or UUID.search(text) or STAMP.search(text) or HEX.search(text)
                or re.match(r'(?i)^(?:IMG|DSC|PXL|DSCF|DCIM)[_ -]*\d', text)
                or re.match(r'(?i)^ariadne[_-]', text))


def archive_filename(item, day, extension):
    from .semantic import assess_title
    title = item.get('title') or ''
    kind = (item.get('details') or {}).get('asset_type','image')
    # Keep established production identifiers when they contain a useful code.
    functional = (kind in ('overlay','production thumbnail') and
                  re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*\d[A-Za-z0-9_-]*', title or '')
                  and not machine_name(title))
    state_name = functional_state_name(title)
    if state_name:
        description = state_name
    elif functional:
        description = title
    else:
        suggested = (item.get('suggestion') or {}).get('short_name','')
        choices = [title, suggested] if not machine_name(title) else [suggested, title]
        description = ''
        for choice in choices:
            if not choice: continue
            cleaned = clean_description(choice)
            if (not machine_name(cleaned) and assess_title(cleaned,kind)=='meaningful'
                    and cleaned.lower() not in ('ariadne','untitled thumbnail')):
                description = cleaned; break
        if not description:
            raise ValueError('A descriptive archive name is required. Edit the title using the saved analysis.')
    if not re.fullmatch(r'\.[a-zA-Z0-9]{1,8}',extension): raise ValueError('Invalid image extension.')
    name = day.isoformat() + '-' + slug(description) + extension
    validate_filename(name)
    return name


def validate_filename(name):
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})-([a-z0-9]+(?:-[a-z0-9]+)*)\.[A-Za-z0-9]{1,8}', str(name))
    if not match: raise ValueError('Archive filename must be YYYY-MM-DD-descriptive-name.ext.')
    try: date.fromisoformat(match[1])
    except ValueError as exc: raise ValueError('Invalid archive filename date.') from exc
    body = match[2]
    if (STAMP.search(body) or UUID.search(body) or HEX.search(body) or GENERATED.match(body)
            or re.match(r'^(?:(?:img|dsc|pxl|dscf|dcim)-?\d|untitled(?:-|$))',body)
            or body in ('image','photo','untitled','file')):
        raise ValueError('Archive filename contains a machine identifier or lacks a description.')
    return name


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


def proposal(catalogue, item, details=None, *, source_root='inbox', preserve_filename=False):
    details = details or {}
    source = catalogue.path(source_root, item['path'])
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
    filename = source.name if preserve_filename else archive_filename(dict(item,details=details),day,source.suffix)
    base, ext = Path(filename).stem, Path(filename).suffix
    relative = f'{folder}/{day.year}/{filename}'
    if not preserve_filename and len(str(catalogue.roots['archive'] / relative)) > 240:
        base = day.isoformat() + '-' + slug(base[11:])[:40]
        relative = f'{folder}/{day.year}/{base}{ext}'
    if len(str(catalogue.roots['archive'] / relative)) > 240:
        raise ValueError('Archive path is too long.')
    if not preserve_filename: validate_filename(Path(relative).name)
    return {'relative': relative, 'filename': Path(relative).name, 'date': day.isoformat(),
            'date_source': provenance, 'asset_type': type_name, 'primary_category': primary}
