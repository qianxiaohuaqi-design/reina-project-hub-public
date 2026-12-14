"""Project MCP, with owner approval required for every remote change."""

from typing import Any, Literal

from mcp.server import MCPServer

from agent_mcp.backend import Backend
from agent_mcp.transport import APPROVED_WRITE, READ_TOOL, require_write_scope, run


backend = Backend('/api/project-mcp', 'DAYLIGHT_PROJECT_MCP', 'dlp_')
mcp = MCPServer('Daylight Projects')


def project_snapshot(project_id: int | None = None) -> dict[str, Any]:
    """Read projects, tasks, milestones and features. Save the target's mcp_version before proposing an edit."""
    return backend.json('/snapshot', project_id=project_id)


def project_activity(project_id: int | None = None) -> dict[str, Any]:
    """Read recent project-management events."""
    return backend.json('/history', project_id=project_id)


def project_heatmap(start: str, end: str) -> dict[str, Any]:
    """Read work counts for YYYY-MM-DD dates; private calendar entries are excluded."""
    return backend.json('/heatmap', start=start, end=end)


def project_prepare(
    request_id: str, action: Literal['create_task', 'change_task_status', 'update_next_step', 'propose_feature'],
    expected_version: str, payload: dict, reason: str, target_id: int | None = None,
) -> dict[str, Any]:
    """Queue an exact operation for the owner at /mcp-review/. No project data changes yet.

    Use a stable request_id. For create_task supply title, optional description, priority,
    plan_date, due_date, and project_id matching target_id. For unassigned tasks omit both IDs
    and use expected_version='unassigned'. For task status supply status (todo, doing, done).
    For project next step supply next_step. Feature drafts take title, source_note and optional
    description and acceptance_criteria. The target mcp_version comes from project_snapshot.
    """
    require_write_scope('projects')
    return backend.json('/prepare', payload={
        'request_id': request_id, 'action': action, 'expected_version': expected_version,
        'payload': payload, 'reason': reason, 'target_id': target_id,
    })


def project_apply(preview_id: str, request_id: str) -> dict[str, Any]:
    """Apply only after the owner approves the preview. Reuse the same request_id for retries."""
    require_write_scope('projects')
    return backend.json('/apply', payload={'preview_id': preview_id, 'request_id': request_id})


def register_tools(server):
    for tool in (project_snapshot, project_activity, project_heatmap):
        server.add_tool(tool, annotations=READ_TOOL)
    for tool in (project_prepare, project_apply):
        server.add_tool(tool, annotations=APPROVED_WRITE)


register_tools(mcp)


if __name__ == '__main__':
    run(mcp, backend)
