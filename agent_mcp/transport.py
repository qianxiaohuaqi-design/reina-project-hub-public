"""Optional private Streamable HTTP transport and the default stdio mode."""

from argparse import ArgumentParser
from contextvars import ContextVar
import os

import anyio
from mcp.types import ToolAnnotations
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from agent_mcp.backend import BackendError, request_token


READ_TOOL = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
APPROVED_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
oauth_scopes = ContextVar('daylight_mcp_oauth_scopes', default=None)


def require_write_scope(group):
    scopes = oauth_scopes.get()
    if scopes is not None and 'write' not in scopes and f'{group}.write' not in scopes:
        raise BackendError(403)


class ConnectorAuth:
    def __init__(self, app, backend, oauth=None, scoped_backends=None, oauth_passthrough=False):
        self.app = app
        self.backend = backend
        self.oauth = oauth
        self.scoped_backends = scoped_backends
        self.oauth_passthrough = oauth_passthrough

    async def __call__(self, scope, receive, send):
        authorizations = Headers(scope=scope).getlist('authorization')
        header = authorizations[0] if len(authorizations) == 1 else ''
        token = header[7:] if header[:7].casefold() == 'bearer ' else ''
        access = None
        challenge = 'Bearer'
        if self.oauth:
            realm, connector = self.oauth
            scope_names = ' '.join(realm.connection_scopes)
            challenge += f' resource_metadata="{realm.metadata_url}", scope="{scope_names}"'
            access = await realm.load_access_token(token) if token.startswith('dla_') and len(token) == 47 else None
            if access is None:
                await JSONResponse({'error': 'Authorization required'}, 401,
                                   headers={'WWW-Authenticate': challenge})(scope, receive, send)
                return
            if self.oauth_passthrough:
                pass  # Forward the verified OAuth bearer, not a shared principal.
            elif self.scoped_backends is None:
                token = connector
            else:
                token = {backend.env_prefix: secret for group, (backend, secret) in self.scoped_backends.items()
                         if f'{group}.read' in access.scopes}
        if self.backend is not None:
            try:
                await anyio.to_thread.run_sync(lambda: self.backend.json('/identity', token=token))
            except BackendError as exc:
                status = 401 if exc.status == 401 else 403 if exc.status == 403 else 503
                response = JSONResponse({'error': 'Connector unavailable'}, status_code=status,
                                        headers={'WWW-Authenticate': challenge} if status == 401 else None)
                await response(scope, receive, send)
                return
            except RuntimeError:
                await JSONResponse({'error': 'Connector unavailable'}, status_code=503)(scope, receive, send)
                return
        context = request_token.set(token)
        scopes = oauth_scopes.set(access.scopes if access else None)
        try:
            await self.app(scope, receive, send)
        finally:
            oauth_scopes.reset(scopes)
            request_token.reset(context)


def http_app(server, backend, *, oauth=None, scoped_backends=None, oauth_passthrough=False):
    if oauth_passthrough and (oauth is None or backend is None or scoped_backends is not None):
        raise ValueError('OAuth passthrough requires one OAuth-verifying backend')
    security = None
    if scoped_backends is not None:
        if oauth is None or backend is not None or set(scoped_backends) != set(oauth[0].scope_groups):
            raise ValueError('Match each scoped Daylight backend to its OAuth group')
    elif backend is None:
        raise ValueError('A Daylight backend is required')
    if oauth:
        realm = oauth[0]
        security = TransportSecuritySettings(allowed_hosts=[realm.hostname], allowed_origins=[realm.origin])
    app = server.streamable_http_app(json_response=True, stateless_http=True, max_request_body_size=3_000_000 if oauth_passthrough else 2_000_000,
                                    transport_security=security)
    # Wrap the route's actual ASGI handler. Starlette also matches under root_path,
    # so a separate check against the raw request path can miss matched requests.
    routes = [route for route in app.routes if getattr(route, 'path', None) == '/mcp']
    if len(routes) != 1:
        raise RuntimeError('Unexpected MCP SDK transport routes')
    routes[0].app = ConnectorAuth(routes[0].app, backend, oauth, scoped_backends, oauth_passthrough)
    if oauth:
        from agent_mcp.oauth import OAuthBoundary

        realm, connector = oauth
        bindings = scoped_backends.values() if scoped_backends is not None else [(backend, connector)]
        if not oauth_passthrough and any(not target.token_pattern.fullmatch(token) for target, token in bindings):
            raise ValueError('Set the dedicated Daylight connector principal token before starting OAuth')
        app.routes.extend(realm.routes())
        app.add_middleware(OAuthBoundary, oauth=realm)
    return app


def run(server, backend):
    parser = ArgumentParser()
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--http-port', type=int, help='Private Bearer-based Streamable HTTP on 127.0.0.1')
    transport.add_argument('--oauth-port', type=int, help='OAuth Streamable HTTP origin for Cloudflare Tunnel')
    args = parser.parse_args()
    if args.http_port is None and args.oauth_port is None:
        server.run(transport='stdio')
        return
    import uvicorn

    config = None
    if args.oauth_port is not None:
        from agent_mcp.oauth import OAuthRealm

        config = (OAuthRealm.from_environment(backend.env_prefix), os.environ[backend.env_prefix + '_TOKEN'])
    uvicorn.run(http_app(server, backend, oauth=config), host='127.0.0.1', port=args.oauth_port or args.http_port,
                access_log=False, proxy_headers=False)
