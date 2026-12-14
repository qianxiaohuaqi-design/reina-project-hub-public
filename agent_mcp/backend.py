"""Constrained access from MCP tools to one configured Daylight API."""

import json
import os
import re
from contextvars import ContextVar
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


request_token = ContextVar('daylight_mcp_request_token', default=None)
MAX_JSON = 16_000_000


class BackendError(RuntimeError):
    def __init__(self, status):
        self.status = status
        detail = {
            401: 'Connector authentication required', 403: 'Current authorization or human approval required',
            404: 'Resource unavailable', 409: 'Revision conflict or request ID mismatch',
            410: 'Preview or export expired', 413: 'Size budget exceeded', 422: 'Invalid operation fields or values',
            429: 'Connector request budget exceeded', 503: 'Optional export renderer unavailable',
        }.get(status, 'Daylight API request failed')
        super().__init__(f'HTTP {status}: {detail}')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def path_part(value):
    if (not value or len(value) > 100 or value in ('.', '..')
            or any(ch in '/\\%' or ord(ch) < 32 for ch in value)):
        raise RuntimeError('Invalid Daylight identifier')
    return quote(value, safe='')


class Backend:
    def __init__(self, prefix, env_prefix, token_prefix, default_origin=''):
        self.prefix = prefix
        self.env_prefix = env_prefix
        self.token_pattern = re.compile(re.escape(token_prefix) + r'[A-Za-z0-9_-]{43}')
        self.default_origin = default_origin

    def origin(self):
        name = self.env_prefix + '_URL'
        value = os.getenv(name, self.default_origin)
        if any(ch.isspace() or ch == '\\' for ch in value):
            raise RuntimeError(f'Invalid {name}')
        try:
            url = urlsplit(value)
            port = url.port
        except ValueError:
            raise RuntimeError(f'Invalid {name}') from None
        if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
                or url.path not in ('', '/') or url.query or url.fragment or port == 0):
            raise RuntimeError(f'{name} must be an HTTP(S) origin')
        if url.scheme == 'http' and url.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise RuntimeError('Daylight MCP requires HTTPS outside loopback')
        return f'{url.scheme}://{url.netloc}'

    def request(self, path, *, limit, token=None, payload=None, query=None, accept='application/json'):
        if token is None:
            token = request_token.get()
            if isinstance(token, dict):
                if self.env_prefix not in token:
                    raise BackendError(403)
                token = token[self.env_prefix]
            if token is None:
                token = os.getenv(self.env_prefix + '_TOKEN', '')
        if not self.token_pattern.fullmatch(token):
            raise BackendError(401)
        if not path.startswith('/') or path.startswith('//'):
            raise RuntimeError('Invalid Daylight API route')
        url = self.origin() + self.prefix + path
        if query:
            url += '?' + urlencode({key: value for key, value in query.items() if value is not None})
        headers = {'Authorization': f'Bearer {token}', 'Accept': accept, 'X-Workspace-Request': '1'}
        if payload is not None:
            headers['Content-Type'] = 'application/json'
        req = Request(url, headers=headers, data=None if payload is None else json.dumps(payload, allow_nan=False).encode())
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=24) as response:
                status = response.status
                data = response.read(limit + 1)
                metadata = response.headers
        except HTTPError as exc:
            exc.close()
            raise BackendError(exc.code) from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError('Daylight API is unreachable') from None
        except IncompleteRead:
            raise BackendError(502) from None
        if len(data) > limit:
            raise BackendError(413)
        if accept == '*/*':
            length = metadata.get('Content-Length', '')
            if status != 200 or not length.isdecimal() or int(length) != len(data):
                raise BackendError(502)
        return data, metadata

    def json(self, path, *, token=None, payload=None, **query):
        data, _ = self.request(path, limit=MAX_JSON, token=token, payload=payload, query=query)
        try:
            result = json.loads(data)
        except (ValueError, RecursionError):
            raise RuntimeError('Daylight API returned invalid JSON') from None
        if not isinstance(result, dict):
            raise RuntimeError('Daylight API returned an unexpected result')
        return result
