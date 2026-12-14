"""One remote Daylight connector with independent project and Studio grants."""

from argparse import ArgumentParser
import os

from mcp.server import MCPServer

from agent_mcp import project_server, studio_server
from agent_mcp.oauth import OAuthRealm
from agent_mcp.transport import http_app


SCOPE_GROUPS = ('projects', 'studio')


def create_app(realm, project_token, studio_token):
    server = MCPServer('Daylight')
    project_server.register_tools(server)
    studio_server.register_tools(server)
    return http_app(server, None, oauth=(realm, None), scoped_backends={
        'projects': (project_server.backend, project_token),
        'studio': (studio_server.backend, studio_token),
    })


def main():
    import uvicorn

    parser = ArgumentParser()
    parser.add_argument('--port', type=int, default=18863)
    args = parser.parse_args()
    if os.getenv("DAYLIGHT_COLLABORATION_ENABLED", "").lower() == "true":
        from agent_mcp.collaboration_server import create_app as create_collaboration_app
        realm = OAuthRealm.from_environment("DAYLIGHT_MCP", scope_groups=("collaboration",))
        app = create_collaboration_app(realm)
    else:
        realm = OAuthRealm.from_environment('DAYLIGHT_MCP', scope_groups=SCOPE_GROUPS)
        app = create_app(realm, os.environ['DAYLIGHT_PROJECT_MCP_TOKEN'], os.environ['DAYLIGHT_STUDIO_AGENT_TOKEN'])
    uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False, proxy_headers=False)


if __name__ == '__main__':
    main()
