"""Shared, library-independent reference image viewer resources."""
from pathlib import Path

WEB = Path(__file__).with_name('web')


def resource(name):
    if name not in ('reference-viewer.js', 'reference-viewer.css'):
        raise KeyError('Unknown viewer resource.')
    mime = 'text/javascript' if name.endswith('.js') else 'text/css'
    return mime + '; charset=utf-8', (WEB / name).read_bytes()
