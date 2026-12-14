"""Studio MCP v2 stdio bridge. Run `python -m agent_mcp.studio_server`.

Set DAYLIGHT_STUDIO_AGENT_URL to the API origin and DAYLIGHT_STUDIO_AGENT_TOKEN
to the Studio principal's token in the MCP client's secret environment.
"""

import base64
import json
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

from mcp.server import MCPServer
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, TextContent

from agent_mcp.backend import Backend, path_part as _segment
from agent_mcp.transport import APPROVED_WRITE, READ_TOOL, require_write_scope, run


PREFIX = '/api/agent/studio'
backend = Backend(PREFIX, 'DAYLIGHT_STUDIO_AGENT', 'dls_', default_origin='http://127.0.0.1:8765')
_request = backend.json
mcp = MCPServer('Daylight Studio')
DOWNLOAD_WIDGET = 'ui://daylight-studio/export.html'


def studio_list(folder_id: str | None = None, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
    """List metadata for explicitly authorized Studio entries, optionally within a folder."""
    return _request('/entries', folder_id=folder_id, cursor=cursor, limit=limit)


def studio_search(query: str, folder_id: str | None = None, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Search the names and content of Studio entries this principal can read."""
    return _request('/search', query=query, folder_id=folder_id, cursor=cursor, limit=limit)


def studio_read(file_id: str) -> dict[str, Any]:
    """Read the current content and revision of one authorized Studio file."""
    return _request(f'/entries/{_segment(file_id)}')


def studio_prepare(
    request_id: str, action: Literal['create', 'replace', 'append_note', 'patch_note', 'patch_cells', 'restore'],
    expected_revision: int, payload: dict, reason: str, file_id: str | None = None,
    parent_id: str | None = None,
) -> dict[str, Any]:
    """Prepare an exact diff for human review. Reuse request_id on retry.

    Actions and payloads: create with parent_id and {name, kind, content, references?};
    replace with {content}; append_note with {text}; patch_note with {start, end, text}
    using zero-based Unicode code points and exclusive end; patch_cells with
    {sheet_id, cells: [{r, c, value}]} using zero-based coordinates and null to clear;
    restore with {version_id}. Actions other than create require file_id.
    """
    require_write_scope('studio')
    return _request('/operations/prepare', payload={
        'request_id': request_id, 'action': action, 'expected_revision': expected_revision,
        'payload': payload, 'reason': reason, 'file_id': file_id, 'parent_id': parent_id,
    })


def studio_apply(preview_id: str, request_id: str) -> dict[str, Any]:
    """Apply a human-approved preview using the same request_id supplied to prepare."""
    require_write_scope('studio')
    return _request('/operations/apply', payload={'preview_id': preview_id, 'request_id': request_id})


def studio_export(
    file_id: str, format: Literal['json', 'source', 'md', 'html', 'csv', 'xlsx', 'svg', 'png'], revision: int,
) -> dict[str, Any]:
    """Create a short-lived Studio export. Use studio_download_export with the returned export_id to fetch the actual file."""
    return _request('/exports', payload={'file_id': file_id, 'format': format, 'revision': revision})


def studio_download_widget() -> str:
    return Path(__file__).with_name('download_widget.html').read_text(encoding='utf-8')


def studio_download_export(export_id: str) -> CallToolResult:
    """Fetch the actual file as an MCP binary resource. The same authorized identity must own the unexpired export."""
    ticket = _segment(export_id)
    artifact, headers = backend.request(f'/exports/{ticket}', limit=4_000_000, accept='*/*')
    _, _, encoded_name = headers.get('Content-Disposition', '').partition("filename*=UTF-8''")
    name = unquote(encoded_name) if encoded_name else 'Daylight Studio export'
    mime = headers.get_content_type()
    info = {'file_name': name, 'content_type': mime, 'byte_count': len(artifact)}
    return CallToolResult(structured_content=info, content=[
        TextContent(type='text', text=json.dumps(info, ensure_ascii=False)),
        EmbeddedResource(type='resource', resource=BlobResourceContents(
            uri=f'daylight-studio://exports/{ticket}', mime_type=mime, blob=base64.b64encode(artifact).decode('ascii'),
        )),
    ])


def studio_versions(
    file_id: str, cursor: int | None = None, limit: int = 20, revision: int | None = None,
) -> dict[str, Any]:
    """List retained authorized revisions, or read one snapshot by supplying revision."""
    path = f'/entries/{_segment(file_id)}/versions'
    if revision is not None:
        return _request(f'{path}/{revision}')
    return _request(path, cursor=cursor, limit=limit)


def studio_prepare_restore(
    file_id: str, version_id: int, expected_revision: int, request_id: str, reason: str,
) -> dict[str, Any]:
    """Prepare a historical content restore for human review. Reuse request_id on retry."""
    require_write_scope('studio')
    return _request('/operations/prepare-restore', payload={
        'file_id': file_id, 'version_id': version_id, 'expected_revision': expected_revision,
        'request_id': request_id, 'reason': reason,
    })


def register_tools(server):
    for tool in (studio_list, studio_search, studio_read, studio_export, studio_versions):
        server.add_tool(tool, annotations=READ_TOOL)
    for tool in (studio_prepare, studio_apply, studio_prepare_restore):
        server.add_tool(tool, annotations=APPROVED_WRITE)
    server.add_tool(studio_download_export, annotations=READ_TOOL,
                    meta={'ui': {'resourceUri': DOWNLOAD_WIDGET}, 'openai/outputTemplate': DOWNLOAD_WIDGET})
    server.resource(DOWNLOAD_WIDGET, name='Daylight file download', mime_type='text/html;profile=mcp-app',
                    meta={'ui': {'prefersBorder': True}})(studio_download_widget)


register_tools(mcp)


if __name__ == '__main__':
    run(mcp, backend)
