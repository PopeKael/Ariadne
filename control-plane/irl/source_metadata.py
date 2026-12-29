"""Bounded read-only extraction of embedded and companion image metadata."""
import json
from datetime import datetime
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from PIL import IptcImagePlugin

LIMIT = 256 * 1024


def origin_hint(facts):
    """Metadata can suggest origin, but only an operator can confirm it."""
    generation = facts.get('generation') or {}
    if any(generation.get(k) for k in ('parameters', 'prompt', 'workflow', 'negative_prompt')):
        return {'origin':'ai-generated', 'basis':'inferred', 'evidence':'Embedded generation parameters or workflow'}
    exif = facts.get('exif') or {}
    if exif.get('make') and exif.get('model'):
        return {'origin':'photograph', 'basis':'inferred', 'evidence':'EXIF camera make and model'}
    return {'origin':'unknown', 'basis':'unknown', 'evidence':'No conclusive embedded origin evidence'}


def with_origin_evidence(result, facts):
    hint = origin_hint(facts)
    result = dict(result)
    # Visual guesses never become confirmed provenance automatically.
    if hint['basis'] == 'inferred':
        result.update(origin=hint['origin'], origin_evidence=hint['evidence'])
    return result


def exif_fields(image):
    """Extract a bounded set of useful EXIF values for display."""
    try:
        exif = image.getexif()
        try: nested = exif.get_ifd(34665)
        except (KeyError, ValueError, TypeError, OSError): nested = {}
        names = {270:'description', 271:'make', 272:'model', 305:'software',
                 306:'modified', 315:'artist', 33432:'copyright', 36867:'captured',
                 36868:'digitized', 33434:'exposure', 33437:'aperture', 42036:'lens'}
        result = {}
        for tag, name in names.items():
            value = exif.get(tag, nested.get(tag))
            if isinstance(value, (str, bytes, int, float)) or (value is not None and hasattr(value, 'numerator')):
                cleaned = text(value, 1000)
                if cleaned: result[name] = cleaned
        return result
    except (OSError, ValueError, TypeError, SyntaxError):
        return {}


def text(value, limit=65536):
    if isinstance(value, bytes):
        value = value[:limit].decode('utf-8', errors='replace')
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', str(value))[:limit].strip()


def embedded(image):
    result = {}
    try:
        iptc = IptcImagePlugin.getiptcinfo(image) or {}
        names = {(2,5):'title',(2,25):'subject',(2,120):'description',(2,80):'creator',(2,116):'copyright'}
        fields = {names[k]:text(v) for k,v in iptc.items() if k in names}
        if fields: result['iptc'] = fields
    except (ValueError, OSError, SyntaxError):
        pass
    xmp = image.info.get('xmp') or image.info.get('XML:com.adobe.xmp')
    if xmp:
        raw = text(xmp)
        fields = {}
        if not re.search(r'<!\s*(DOCTYPE|ENTITY)', raw, re.I):
            try:
                root = ET.fromstring(raw)
                for key in ('title','description','subject'):
                    nodes = root.iter('{http://purl.org/dc/elements/1.1/}' + key)
                    values = [text(t, 4000) for n in nodes for t in n.itertext() if t.strip()]
                    if values: fields[key] = values if key == 'subject' else values[0]
            except ET.ParseError:
                pass
        result['xmp'] = {'raw':raw, 'fields':fields}
    generation = {str(k):text(v) for k,v in image.info.items() if str(k).casefold() in
                  ('parameters','prompt','workflow','negative_prompt','seed','model','software') and isinstance(v,(str,bytes))}
    if generation: result['generation'] = generation
    if any(b'c2pa' in data.lower() for marker,data in getattr(image, 'applist', ()) if marker == 'APP11'):
        result['content_credentials'] = 'C2PA marker present; signature not verified'
    return result


def exif_dates(exif, nested=None):
    nested = nested or {}
    result = {}
    for tag, label in ((36867,'DateTimeOriginal'),(36868,'DateTimeDigitized'),(306,'DateTime')):
        try:
            parsed = datetime.strptime(text(exif.get(tag,nested.get(tag,''))), '%Y:%m:%d %H:%M:%S')
            if 1900 <= parsed.year <= datetime.now().year + 1:
                result[label] = parsed.isoformat(timespec='seconds')
        except ValueError:
            pass
    return result


def companions(path):
    results = []
    candidates = [path.with_suffix(ext) for ext in ('.json','.xmp','.txt')] + [Path(str(path)+'.json')]
    for candidate in candidates:
        if not candidate.is_file() or candidate.is_symlink(): continue
        if candidate.stat().st_size > LIMIT: continue
        with candidate.open('rb') as f: raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT: continue
        value = text(raw, LIMIT)
        if candidate.suffix.lower() == '.json':
            try: value = json.loads(value)
            except (ValueError, RecursionError): pass
        results.append({'name':candidate.name, 'content':value})
    return results
