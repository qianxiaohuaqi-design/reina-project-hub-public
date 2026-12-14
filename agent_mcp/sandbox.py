"""Start a disposable Daylight API for private connector acceptance."""

from argparse import ArgumentParser
from getpass import getpass
import os
from pathlib import Path
from tempfile import mkdtemp


def main():
    parser = ArgumentParser()
    parser.add_argument('--port', type=int, default=18765)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or args.port == 8765:
        parser.error('Choose a separate loopback test port')
    password = os.getenv('DAYLIGHT_MCP_SANDBOX_PASSWORD') or getpass('Disposable Daylight password: ')
    if len(password) < 12 or password == os.getenv('WORKSPACE_PASSWORD'):
        parser.error('Use a new test password at least 12 characters long')

    root = Path(__file__).resolve().parents[1] / '.testdata'
    root.mkdir(exist_ok=True)
    database = mkdtemp(prefix='mcp-sandbox-', dir=root)
    origin = f'http://127.0.0.1:{args.port}'
    os.environ.update(
        DATA_DIR=database, WORKSPACE_PASSWORD=password, APP_ORIGIN=origin, ALLOWED_HOSTS='127.0.0.1',
        SESSION_SECURE='false', DAYLIGHT_AGENT_READ_TOKEN='', DAYLIGHT_AGENT_WRITE_TOKEN='',
        DAYLIGHT_PROJECT_MCP_ENABLED='true', DAYLIGHT_STUDIO_AGENT_ENABLED='true', DAYLIGHT_MCP_RENDER_ENABLED='true',
    )
    import uvicorn

    print(f'Disposable Daylight: {origin}; database: {database}', flush=True)
    uvicorn.run('app.main:app', host='127.0.0.1', port=args.port, access_log=False, proxy_headers=False)


if __name__ == '__main__':
    main()
