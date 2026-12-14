"""Subprocess renderer; receives only authorized document data over stdin."""

import json
import os
from pathlib import Path
import sys
from mimetypes import guess_type
from urllib.parse import unquote, urlsplit

from app.studio_render import MAX_ARTIFACT, MAX_INPUT


def main():
    from playwright.sync_api import Error, TimeoutError, sync_playwright

    fmt = sys.argv[1]
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        return 3
    payload = json.loads(raw)
    root = Path(__file__).resolve().parents[1] / 'studio-ui' / 'dist'
    assets = (root / 'assets').resolve()
    origin = 'http://daylight-render.invalid'
    address = origin + '/studio/render/'

    def assets_only(route):
        url = urlsplit(route.request.url)
        prefix = '/studio/assets/'
        if route.request.method != 'GET' or f'{url.scheme}://{url.netloc}' != origin:
            route.abort()
            return
        if route.request.url == address:
            path = root / 'render.html'
        elif url.path.startswith(prefix):
            relative = unquote(url.path[len(prefix):])
            if not relative or any(mark in relative for mark in ('\\', ':', '\x00')):
                route.abort()
                return
            path = (assets / relative).resolve()
            if not path.is_relative_to(assets):
                route.abort()
                return
        else:
            route.abort()
            return
        if not path.is_file():
            route.abort()
            return
        mime = 'text/javascript' if path.suffix == '.js' else guess_type(path.name)[0]
        route.fulfill(status=200, path=str(path), content_type=mime or 'application/octet-stream')

    stage = 'browser startup'
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, chromium_sandbox=True, timeout=6_000,
                executable_path=os.getenv('DAYLIGHT_MCP_RENDER_CHROME') or None,
                args=['--disable-background-networking', '--disable-component-update', '--no-first-run'])
            page = browser.new_page(viewport={'width': 1100, 'height': 780}, accept_downloads=True,
                                    service_workers='block', reduced_motion='reduce')
            page.route('**/*', assets_only)
            page.route_web_socket('**/*', lambda connection: connection.close())
            stage = 'asset load'
            response = page.goto(address, wait_until='load', timeout=5_000)
            if response is None or not response.ok:
                return 1
            stage = 'editor initialization'
            page.wait_for_function('typeof window.renderStudioExport === "function"', timeout=3_000)
            page.evaluate('([file, related]) => window.renderStudioExport(file, related)', payload)
            button = page.get_by_role('button', name=fmt.upper(), exact=True)
            stage = 'editor download'
            with page.expect_download(timeout=7_000) as pending:
                button.click(timeout=4_000)
            file = Path(pending.value.path())
            if file.stat().st_size > MAX_ARTIFACT:
                return 3
            data = file.read_bytes()
            browser.close()
    except TimeoutError:
        print(f'Studio render timeout during {stage}', file=sys.stderr)
        return 2 if stage == 'editor download' else 1
    except Error:
        print(f'Studio render browser error during {stage}', file=sys.stderr)
        return 1
    sys.stdout.buffer.write(data)
    return 0


if __name__ == '__main__':
    sys.exit(main())
