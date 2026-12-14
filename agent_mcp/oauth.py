"""Daylight OAuth state and consent. The MCP SDK handles OAuth protocol exchange."""

from contextlib import contextmanager
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
from secrets import compare_digest, token_urlsafe
import sqlite3
from time import time
from urllib.parse import parse_qs, urlencode, urlsplit

from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError, RefreshToken,
    RegistrationError, TokenError, construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect, Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route


ACCESS_SECONDS = 900
REFRESH_SECONDS = 30 * 86400
PENDING_SECONDS = 300
COOKIE = 'daylight_oauth_csrf'
APPROVAL_PATH = '/oauth/approve'
NO_STORE = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
PAGE_HEADERS = {**NO_STORE, 'Referrer-Policy': 'strict-origin',
                'Content-Security-Policy': "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
                'X-Content-Type-Options': 'nosniff'}


def digest(value):
    return sha256(value.encode()).hexdigest()


class OAuthRealm:
    def __init__(self, database, origin, approval_key, callbacks, *, allow_write=False, scope_groups=()):
        url = urlsplit(origin)
        if (url.scheme != 'https' or not url.hostname or url.netloc != url.hostname or
                origin != f'https://{url.hostname}'):
            raise ValueError('The OAuth issuer must be a canonical HTTPS hostname')
        if len(approval_key) < 32 or not approval_key.isascii():
            raise ValueError('Generate a dedicated OAuth approval key of at least 32 ASCII characters')
        if not callbacks or any(
            (value := urlsplit(callback)).scheme != 'https' or not value.hostname or not value.path
            or value.username is not None or value.query or value.fragment for callback in callbacks
        ):
            raise ValueError('Configure the exact HTTPS client callback allowlist')
        self.database = Path(database)
        self.origin = origin
        self.hostname = url.hostname
        self.resource = origin + '/mcp'
        self.metadata_url = origin + '/.well-known/oauth-protected-resource/mcp'
        self.approval_hash = digest(approval_key)
        self.callbacks = frozenset(callbacks)
        callback_origins = {f'https://{urlsplit(uri).netloc}' for uri in callbacks}
        self.page_headers = {**PAGE_HEADERS, 'Content-Security-Policy':
            PAGE_HEADERS['Content-Security-Policy'].replace("form-action 'self'", "form-action 'self' " + ' '.join(sorted(callback_origins)))}
        self.scope_groups = tuple(scope_groups)
        prefixes = [f'{group}.' for group in self.scope_groups] or ['']
        self.read_scopes = [prefix + 'read' for prefix in prefixes]
        self.write_scopes = [prefix + 'write' for prefix in prefixes]
        self.scopes = [*self.read_scopes, *(self.write_scopes if allow_write else []), 'offline_access']
        self.connection_scopes = [*self.read_scopes, 'offline_access'] if self.scope_groups else self.read_scopes
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database.touch(mode=0o600, exist_ok=True)
        with self.transaction() as db:
            db.execute('CREATE TABLE IF NOT EXISTS settings (origin TEXT PRIMARY KEY)')
            row = db.execute('SELECT origin FROM settings').fetchone()
            if row is None:
                db.execute('INSERT INTO settings VALUES (?)', (self.origin,))
            elif row['origin'] != self.origin:
                raise ValueError('Separate OAuth state databases are required for each issuer')
            db.execute('''CREATE TABLE IF NOT EXISTS clients
                          (id TEXT PRIMARY KEY, data TEXT NOT NULL, expires INTEGER NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS credentials
                          (hash TEXT PRIMARY KEY, kind TEXT NOT NULL, client TEXT NOT NULL, family TEXT,
                           expires INTEGER NOT NULL, data TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS credentials_family ON credentials(family)')
            db.execute('CREATE TABLE IF NOT EXISTS rate (key TEXT PRIMARY KEY, minute INTEGER, hits INTEGER)')
            db.execute('''CREATE TABLE IF NOT EXISTS audit
                          (at INTEGER NOT NULL, action TEXT NOT NULL, client TEXT NOT NULL)''')

    @classmethod
    def from_environment(cls, prefix, *, scope_groups=()):
        return cls(os.environ[prefix + '_OAUTH_DB'], os.environ[prefix + '_OAUTH_ORIGIN'],
                   os.environ[prefix + '_OAUTH_APPROVAL_KEY'],
                   os.environ[prefix + '_OAUTH_CALLBACKS'].split(),
                   allow_write=os.getenv(prefix + '_OAUTH_ALLOW_WRITE', '').casefold() == 'true',
                   scope_groups=scope_groups)

    def _valid_scopes(self, scopes):
        granted = set(scopes)
        return (granted <= set(self.scopes) and bool(granted.intersection(self.read_scopes))
                and all(write not in granted or read in granted
                        for read, write in zip(self.read_scopes, self.write_scopes)))

    @contextmanager
    def transaction(self, *, write=True):
        db = sqlite3.connect(self.database, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _audit(db, action, client_id):
        db.execute('INSERT INTO audit VALUES (?, ?, ?)', (int(time()), action, client_id))

    def admits(self, key, limit):
        # Limits are shared by this realm and persist across process restarts.
        minute = int(time()) // 60
        with self.transaction() as db:
            row = db.execute('''INSERT INTO rate VALUES (?, ?, 1)
                ON CONFLICT(key) DO UPDATE SET hits=CASE WHEN minute=excluded.minute THEN hits+1 ELSE 1 END,
                minute=excluded.minute RETURNING hits''', (key, minute)).fetchone()
        return row['hits'] <= limit

    async def get_client(self, client_id):
        with self.transaction(write=False) as db:
            row = db.execute('SELECT data FROM clients WHERE id=? AND (expires=0 OR expires>?)',
                             (client_id, time())).fetchone()
        return OAuthClientInformationFull.model_validate_json(row['data']) if row else None

    async def register_client(self, client):
        redirects = {str(uri) for uri in client.redirect_uris or []}
        if not redirects or not redirects <= self.callbacks:
            raise RegistrationError('invalid_redirect_uri', 'Client callback is not permitted')
        if (set(client.grant_types) - {'authorization_code', 'refresh_token'} or 'authorization_code' not in client.grant_types
                or set(client.response_types) != {'code'}):
            raise RegistrationError('invalid_client_metadata', 'Use OAuth authorization code with PKCE')
        with self.transaction() as db:
            db.execute('DELETE FROM clients WHERE expires!=0 AND expires<=?', (time(),))
            db.execute('DELETE FROM credentials WHERE expires<=?', (time(),))
            db.execute('INSERT INTO clients VALUES (?, ?, ?)',
                       (client.client_id, client.model_dump_json(), int(time()) + 86400))

    @staticmethod
    def _put(db, raw, kind, client_id, model, expires, family=None, *, field=None):
        data = model.model_dump_json(exclude={field} if field else None)
        db.execute('INSERT INTO credentials VALUES (?, ?, ?, ?, ?, ?)',
                   (digest(raw), kind, client_id, family, expires, data))

    @staticmethod
    def _find(db, raw, kind):
        return db.execute('SELECT * FROM credentials WHERE hash=? AND kind=? AND expires>?',
                          (digest(raw), kind, time())).fetchone()

    async def authorize(self, client, params):
        if params.resource not in (None, self.resource):
            raise AuthorizeError('invalid_target', 'Choose this Daylight MCP resource')
        registered = (client.scope or '').split()
        default = ([scope for scope in self.connection_scopes if scope in registered]
                   if self.scope_groups else registered or ['read'])
        scopes = list(dict.fromkeys(params.scopes or default))
        if not self._valid_scopes(scopes):
            raise AuthorizeError('invalid_scope', 'Daylight requires the matching read scope')
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', params.code_challenge):
            raise AuthorizeError('invalid_request', 'S256 code challenge required')
        if not params.redirect_uri_provided_explicitly or str(params.redirect_uri) not in self.callbacks:
            raise AuthorizeError('invalid_request', 'Exact callback required')
        flow = token_urlsafe(32)
        with self.transaction() as db:
            db.execute("DELETE FROM credentials WHERE kind='pending' AND expires<=?", (time(),))
            self._put(db, flow, 'pending', client.client_id, params.model_copy(update={'scopes': scopes}),
                      int(time()) + PENDING_SECONDS)
        return self.origin + APPROVAL_PATH + '?' + urlencode({'flow': flow})

    async def approval(self, request: Request):
        flow = request.query_params.get('flow', '')
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', flow):
            return HTMLResponse('无效的授权请求', 400, PAGE_HEADERS)
        with self.transaction(write=False) as db:
            row = self._find(db, flow, 'pending')
        if not row:
            return HTMLResponse('授权请求已结束，请从客户端重新开始', 400, PAGE_HEADERS)
        params = AuthorizationParams.model_validate_json(row['data'])
        if request.method == 'GET':
            csrf = token_urlsafe(32)
            scopes = escape('、'.join(params.scopes or []))
            response = HTMLResponse(
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Daylight MCP 授权</title>'
                '<h1>Daylight MCP 授权</h1>'
                f'<p>资源 {escape(self.resource)}</p><p>回调 {escape(str(params.redirect_uri))}</p>'
                f'<p>权限 {scopes}</p><form method="post">'
                f'<input type="hidden" name="csrf" value="{csrf}">'
                '<label>本连接器的授权口令 <input name="approval_key" type="password" required autocomplete="off"></label>'
                '<button type="submit">授权</button></form></html>', headers=self.page_headers)
            response.set_cookie(COOKIE, csrf, max_age=PENDING_SECONDS, secure=True, httponly=True, samesite='strict',
                                path=APPROVAL_PATH)
            return response
        if request.headers.get('origin') != self.origin:
            return HTMLResponse('授权来源不匹配', 403, PAGE_HEADERS)
        form = await request.form()
        csrf = request.cookies.get(COOKIE, '')
        posted_csrf = form.get('csrf', '')
        key = form.get('approval_key', '')
        if (not re.fullmatch(r'[A-Za-z0-9_-]{43}', csrf) or not isinstance(posted_csrf, str)
                or not posted_csrf.isascii() or not compare_digest(csrf, posted_csrf)
                or not isinstance(key, str) or not compare_digest(self.approval_hash, digest(key))):
            return HTMLResponse('授权口令或表单校验失败，返回重试', 403, PAGE_HEADERS)
        code = token_urlsafe(32)
        with self.transaction() as db:
            changed = db.execute("DELETE FROM credentials WHERE hash=? AND kind='pending' AND expires>?",
                                 (row['hash'], time())).rowcount
            if not changed:
                return HTMLResponse('授权请求已结束', 400, PAGE_HEADERS)
            now = int(time())
            info = AuthorizationCode(code=code, scopes=params.scopes or [], expires_at=now + 90,
                client_id=row['client'], code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
                redirect_uri_provided_explicitly=True, resource=self.resource)
            self._put(db, code, 'code', row['client'], info, now + 90, field='code')
            # Once the owner approves a client, keep its registration across reauthorization.
            db.execute('UPDATE clients SET expires=0 WHERE id=?', (row['client'],))
            self._audit(db, 'approved', row['client'])
        response = RedirectResponse(construct_redirect_uri(str(params.redirect_uri), code=code,
                                                          state=params.state, iss=self.origin),
                                    303, PAGE_HEADERS)
        response.delete_cookie(COOKIE, path=APPROVAL_PATH, secure=True, httponly=True, samesite='strict')
        return response

    async def load_authorization_code(self, client, code):
        with self.transaction(write=False) as db:
            row = self._find(db, code, 'code')
        if row and row['client'] == client.client_id:
            return AuthorizationCode.model_validate({**json.loads(row['data']), 'code': code})
        return None

    async def load_refresh_token(self, client, token):
        return self._load_token(token, 'refresh', RefreshToken, client.client_id)

    async def load_access_token(self, token):
        return self._load_token(token, 'access', AccessToken)

    def _load_token(self, token, kind, model, client_id=None):
        with self.transaction(write=False) as db:
            row = self._find(db, token, kind)
        if row and (client_id is None or client_id == row['client']):
            data = json.loads(row['data'])
            if self._valid_scopes(data['scopes']) and data['resource'] == self.resource:
                return model.model_validate({**data, 'token': token})
        return None

    def _issue(self, db, client, scopes, family, expiry):
        now = int(time())
        if not self._valid_scopes(scopes):
            raise TokenError('invalid_scope', 'Daylight requires the matching read scope')
        token = 'dla_' + token_urlsafe(32)
        access = AccessToken(token=token, client_id=client, scopes=scopes, resource=self.resource, expires_at=now + ACCESS_SECONDS)
        self._put(db, token, 'access', client, access, access.expires_at, family, field='token')
        refresh = None
        if 'offline_access' in scopes:
            refresh = 'dlr_' + token_urlsafe(32)
            state = RefreshToken(token=refresh, client_id=client, scopes=scopes, resource=self.resource, expires_at=expiry)
            self._put(db, refresh, 'refresh', client, state, expiry, family, field='token')
        return OAuthToken(access_token=token, refresh_token=refresh, expires_in=ACCESS_SECONDS, scope=' '.join(scopes))

    async def exchange_authorization_code(self, client, authorization_code):
        with self.transaction() as db:
            row = self._find(db, authorization_code.code, 'code')
            if not row or row['client'] != client.client_id:
                raise TokenError('invalid_grant')
            db.execute('DELETE FROM credentials WHERE hash=?', (row['hash'],))
            self._audit(db, 'issued', client.client_id)
            return self._issue(db, client.client_id, authorization_code.scopes, token_urlsafe(24), int(time()) + REFRESH_SECONDS)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        with self.transaction() as db:
            row = self._find(db, refresh_token.token, 'refresh')
            if not row or row['client'] != client.client_id:
                raise TokenError('invalid_grant')
            db.execute('DELETE FROM credentials WHERE family=?', (row['family'],))
            self._audit(db, 'refreshed', client.client_id)
            return self._issue(db, client.client_id, scopes, row['family'], row['expires'])

    async def revoke_token(self, token):
        with self.transaction() as db:
            row = db.execute('SELECT family FROM credentials WHERE hash=? AND client=?',
                             (digest(token.token), token.client_id)).fetchone()
            if row:
                db.execute('DELETE FROM credentials WHERE family=?', (row['family'],))
                self._audit(db, 'revoked', token.client_id)

    def is_known_revocation(self, client_id, token):
        if not client_id or not re.fullmatch(r'dl[ar]_[A-Za-z0-9_-]{43}', token):
            return False
        with self.transaction(write=False) as db:
            kind = 'access' if token.startswith('dla_') else 'refresh'
            row = self._find(db, token, kind)
            return row is not None and row['client'] == client_id

    def routes(self):
        registration = ClientRegistrationOptions(enabled=True, valid_scopes=self.scopes, default_scopes=self.scopes)
        settings = AuthSettings(issuer_url=self.origin, resource_server_url=None)
        protocol = create_auth_routes(self, settings.issuer_url, client_registration_options=registration,
                                      revocation_options=RevocationOptions(enabled=True))
        protocol = [route for route in protocol if not route.path.startswith('/.well-known/')]
        protocol.append(Route('/approve', self.approval, methods=['GET', 'POST']))

        async def issuer(_):
            return JSONResponse({
                'issuer': self.origin, 'authorization_endpoint': self.origin + '/oauth/authorize',
                'token_endpoint': self.origin + '/oauth/token', 'registration_endpoint': self.origin + '/oauth/register',
                'revocation_endpoint': self.origin + '/oauth/revoke', 'response_types_supported': ['code'],
                'grant_types_supported': ['authorization_code', 'refresh_token'], 'scopes_supported': self.scopes,
                'token_endpoint_auth_methods_supported': ['none', 'client_secret_basic', 'client_secret_post'],
                'code_challenge_methods_supported': ['S256'], 'authorization_response_iss_parameter_supported': True,
            }, headers=NO_STORE)

        async def resource(_):
            return JSONResponse({'resource': self.resource, 'authorization_servers': [self.origin],
                                 'scopes_supported': self.scopes, 'bearer_methods_supported': ['header']}, headers=NO_STORE)

        return [
            Route('/.well-known/oauth-authorization-server', issuer),
            Route('/.well-known/oauth-authorization-server/mcp', issuer),
            Route('/.well-known/oauth-protected-resource', resource),
            Route('/.well-known/oauth-protected-resource/mcp', resource),
            Mount('/oauth', routes=protocol),
        ]


class OAuthBoundary:
    limits = {'/oauth/register': 30, '/oauth/authorize': 90, '/oauth/approve': 30,
              '/oauth/token': 120, '/oauth/revoke': 60}

    def __init__(self, app, oauth):
        self.app = app
        self.oauth = oauth

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if headers.getlist('host') != [self.oauth.hostname]:
            return await JSONResponse({'error': 'Unknown host'}, 421)(scope, receive, send)
        path, method = scope['path'], scope['method']
        if path not in self.limits:
            return await self.app(scope, receive, send)
        limited = method != 'OPTIONS' and not self.oauth.admits(path, self.limits[path])
        if limited and (path != '/oauth/revoke' or method != 'POST'):
            return await self._rate_limited(scope, receive, send)
        try:
            query = parse_qs(scope.get('query_string', b'').decode('ascii'), keep_blank_values=True, max_num_fields=24)
        except (ValueError, UnicodeDecodeError):
            return await self._invalid(scope, receive, send)
        if len(scope.get('query_string', b'')) > 4096 or any(len(values) != 1 for values in query.values()):
            return await self._invalid(scope, receive, send)

        async def send_authorization_response(message):
            if message['type'] == 'http.response.start' and 300 <= message['status'] < 400:
                outgoing = MutableHeaders(scope=message)
                destination = outgoing.get('location', '')
                parsed = urlsplit(destination)
                if parsed._replace(query='', fragment='').geturl() in self.oauth.callbacks:
                    outgoing['location'] = construct_redirect_uri(destination, iss=self.oauth.origin)
            await send(message)

        respond = send_authorization_response if path == '/oauth/authorize' else send
        if method != 'POST':
            return await self.app(scope, receive, respond)
        wanted = 'application/json' if path == '/oauth/register' else 'application/x-www-form-urlencoded'
        if headers.get('content-type', '').split(';', 1)[0] != wanted:
            return await self._invalid(scope, receive, send)
        body = bytearray()
        try:
            async for chunk in Request(scope, receive).stream():
                body.extend(chunk)
                if len(body) > 8192:
                    return await JSONResponse({'error': 'invalid_request'}, 413, headers=NO_STORE)(scope, receive, send)
        except ClientDisconnect:
            return
        if path != '/oauth/register':
            try:
                form = parse_qs(body.decode('ascii'), keep_blank_values=True, max_num_fields=24)
            except (ValueError, UnicodeDecodeError):
                return await self._invalid(scope, receive, send)
            if any(len(values) != 1 for values in form.values()):
                return await self._invalid(scope, receive, send)
            if path == '/oauth/token' and form.get('resource', [self.oauth.resource]) != [self.oauth.resource]:
                return await JSONResponse({'error': 'invalid_target'}, 400, headers=NO_STORE)(scope, receive, send)
            # Keep revocation available to a credential holder; the SDK still verifies client authentication.
            if limited and not self.oauth.is_known_revocation(form.get('client_id', [''])[0], form.get('token', [''])[0]):
                return await self._rate_limited(scope, receive, send)
            # MCP SDK 2.3's revocation form expects this field even for
            # OAuth public clients and clients authenticated via Basic.
            if path == '/oauth/revoke' and 'client_secret' not in form:
                body.extend(b'&client_secret=')

        async def replay():
            nonlocal body
            if body is not None:
                content, body = bytes(body), None
                return {'type': 'http.request', 'body': content, 'more_body': False}
            return await receive()

        return await self.app(scope, replay, respond)

    @staticmethod
    async def _invalid(scope, receive, send):
        return await JSONResponse({'error': 'invalid_request'}, 400, headers=NO_STORE)(scope, receive, send)

    @staticmethod
    async def _rate_limited(scope, receive, send):
        return await JSONResponse({'error': 'temporarily_unavailable'}, 429,
                                  headers={**NO_STORE, 'Retry-After': '60'})(scope, receive, send)
