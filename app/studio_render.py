"""Render authorized Studio snapshots with their existing browser editors."""

import os
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException
from xml.etree.ElementTree import ParseError


GRAPHIC_KINDS = frozenset({'mind', 'flow', 'board', 'gantt', 'chart'})
MAX_ARTIFACT = 4_000_000
RENDER_SLOTS = BoundedSemaphore(1)
MAX_INPUT = 2_500_000


def _worker_environment(scratch):
    base = ('SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'COMSPEC', 'PROGRAMDATA')
    environment = {key: os.environ[key] for key in base if key in os.environ}
    if sys.platform == 'win32':
        # Installed Chrome uses these paths to distinguish its default profile
        # from the temporary user-data directory created by Playwright.
        for key in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'USERNAME', 'USERDOMAIN'):
            if key in os.environ:
                environment[key] = os.environ[key]
    chromium = os.getenv('DAYLIGHT_MCP_RENDER_CHROME')
    if chromium:
        environment['DAYLIGHT_MCP_RENDER_CHROME'] = str(Path(chromium).resolve())
    browsers = os.getenv('PLAYWRIGHT_BROWSERS_PATH')
    if browsers is None:
        if sys.platform == 'win32':
            cache = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local'))
        elif sys.platform == 'darwin':
            cache = Path.home() / 'Library' / 'Caches'
        else:
            cache = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache'))
        browsers = str(cache / 'ms-playwright')
    root = Path(__file__).resolve().parents[1]
    return {**environment, 'HOME': scratch, 'TEMP': scratch, 'TMP': scratch, 'TMPDIR': scratch,
            'PYTHONPATH': str(root), 'PLAYWRIGHT_BROWSERS_PATH': browsers}


def _safe_uri(value):
    return value.startswith('#') or re.match(r'^data:(?:image/(?:png|jpeg|gif|webp)|font/woff2?|application/(?:font-woff|octet-stream));base64,', value) is not None


def _verify_svg(data):
    try:
        tree = fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ParseError, DefusedXmlException):
        raise HTTPException(422, 'Studio renderer did not return safe SVG') from None
    if tree.tag.rsplit('}', 1)[-1] != 'svg':
        raise HTTPException(422, 'Studio renderer did not return SVG')
    for node in tree.iter():
        tag = node.tag.rsplit('}', 1)[-1].lower()
        if tag in {'script', 'iframe', 'object', 'embed', 'link', 'base'}:
            raise HTTPException(422, 'Studio SVG contains active content')
        values = [node.text or ''] if tag == 'style' else []
        for name, value in node.attrib.items():
            key = name.rsplit('}', 1)[-1].lower()
            if key.startswith('on') or (key in {'src', 'href', 'srcset'} and not _safe_uri(value.strip())):
                raise HTTPException(422, 'Studio SVG contains an external or active resource')
            values.append(value)
        for value in values:
            if re.search(r'@import', value, re.I) or any(
                    not _safe_uri(uri.strip().strip('"\'')) for uri in re.findall(r'url\(([^)]*)\)', value, re.I)):
                raise HTTPException(422, 'Studio SVG contains an external style resource')


def render(entry, entries, fmt):
    if os.getenv('DAYLIGHT_MCP_RENDER_ENABLED', '').casefold() != 'true':
        raise HTTPException(503, 'Studio graphic export worker is disabled')
    payload = json.dumps([entry, entries], ensure_ascii=False, allow_nan=False).encode()
    if len(payload) > MAX_INPUT:
        raise HTTPException(413, 'Studio graphic export inputs are too large')
    if not RENDER_SLOTS.acquire(blocking=False):
        raise HTTPException(429, 'Studio graphic export worker is busy')

    try:
        with TemporaryDirectory(prefix='daylight-render-') as scratch:
            try:
                process = subprocess.run([sys.executable, '-B', '-m', 'app.studio_render_worker', fmt],
                                         input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=scratch,
                                         env=_worker_environment(scratch), timeout=21)
            except (OSError, subprocess.TimeoutExpired):
                raise HTTPException(503, 'Studio graphic export worker did not complete') from None
        if process.returncode == 2:
            raise HTTPException(422, 'Studio document did not produce a graphic; check for empty or invalid content')
        if process.returncode == 3 or len(process.stdout) > MAX_ARTIFACT:
            raise HTTPException(413, 'Studio export exceeds the download budget')
        if process.returncode:
            raise HTTPException(503, 'Studio export browser could not render the document')
        data = process.stdout
    finally:
        RENDER_SLOTS.release()
    if fmt == 'png' and data.startswith(b'\x89PNG\r\n\x1a\n'):
        return data, 'image/png', 'png'
    if fmt == 'svg':
        _verify_svg(data)
        return data, 'image/svg+xml', 'svg'
    raise HTTPException(422, 'Studio renderer did not return the requested format')
