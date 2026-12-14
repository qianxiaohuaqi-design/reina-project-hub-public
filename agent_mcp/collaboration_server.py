"""Opt-in member-aware MCP tools. No legacy shared-principal fallback."""
from typing import Literal, Any
import base64
import json
from urllib.parse import unquote
from uuid import uuid4
from mcp.types import BlobResourceContents, CallToolResult, EmbeddedResource, TextContent, ToolAnnotations
from agent_mcp.studio_server import studio_download_widget, DOWNLOAD_WIDGET

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from agent_mcp.backend import Backend, path_part
from agent_mcp.transport import READ_TOOL, APPROVED_WRITE, require_write_scope, http_app, oauth_scopes
from app.collaboration_records import Change, Content, ReportContent

MUTATION = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)
INVALID_RECORD_INPUT = "Invalid collaboration record fields or values. Check the collaboration_change input schema."

backend = Backend("/api/collaboration-agent", "DAYLIGHT_COLLABORATION", "dla_", "http://127.0.0.1:8765")


def collaboration_identity() -> dict[str, Any]:
    """Check whether the owner has bound this OAuth connection to an enabled member."""
    return backend.json("/identity")


def collaboration_request_access(kind: Literal["project","task","milestone","feature","record","studio","studio_version","studio_export","attachment","project_list","record_list","studio_list","studio_backup","attachment_list","version_list","studio_search","studio_trash","project_activity","project_activity_summary","heatmap","report","work_summary"],
                                 target_id: str, request_id: str, revision: int | None = None,
                                 format: Literal["json","source","md","html","csv","xlsx","svg","png"] | None = None,
                                 attachment_id: str | None = None, day: str | None = None,
                                 query: str | None = None, start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """Request a one-time disclosure of a known resource when its policy is approval.
    The human reviews the exact target on the web. No data is returned until approved.
    Use a stable request_id; revision and format are required for Studio export.
    Authored shared.report rows use record (ID) or record_list (shared.report and optional record day).
    Lists: project_list uses workspace or project ID, record_list uses record kind and optional day,
    studio_list/search uses root or folder ID; studio_search requires query; studio_trash uses root.
    studio_backup uses folder ID. project_activity/summary use workspace or project ID.
    Activity heatmap/report/work_summary use self; heatmap/report require start/end dates. Lists omit denied rows."""
    return backend.json("/access",payload={"kind":kind,"target_id":target_id,"request_id":request_id,
        "revision":revision,"format":format,"attachment_id":attachment_id,"day":day,"query":query,"start":start,"end":end})


def collaboration_redeem_access(ticket: str) -> CallToolResult:
    """Redeem an approved exact-resource ticket once, using the initiating identity.
    Expired, revoked, changed or already consumed tickets cannot release data."""
    result=backend.json("/access/"+path_part(ticket))
    if "file" not in result:
        return CallToolResult(structured_content=result,content=[TextContent(type="text",text=json.dumps(result,ensure_ascii=False))])
    file=result["file"]
    info={"file_name":file["file_name"],"content_type":file["content_type"],
          "byte_count":len(base64.b64decode(file["data_base64"]))}
    return CallToolResult(structured_content=info,content=[
        TextContent(type="text",text=json.dumps(info,ensure_ascii=False)),
        EmbeddedResource(type="resource",resource=BlobResourceContents(
            uri="daylight-studio://exports/"+str(uuid4()),mime_type=file["content_type"],blob=file["data_base64"]))])


def collaboration_projects() -> dict[str, Any]:
    """Read only authorized project, task, milestone and feature rows."""
    return backend.json("/projects")


def collaboration_project_activity(project_id: int | None = None) -> dict[str, Any]:
    """Read authorized project work history, excluding private daily journals."""
    return backend.json("/project-activity",project_id=project_id)


def collaboration_project_activity_summary(project_id: int | None = None) -> dict[str, Any]:
    """Summarize only authorized recent project activity; self-reported notes are not task completion."""
    return backend.json("/project-activity-summary",project_id=project_id)


def collaboration_project_deletion_preview(entity: Literal["project","milestone"], identifier: int) -> dict[str, Any]:
    """Preview authorized dependent deletion or detachment. Use cascade_context in deletion payload."""
    return backend.json("/project-deletion-preview",entity=entity,identifier=identifier)


def collaboration_project_change(action: Literal["create_task","change_task_status","update_next_step","propose_feature",
                                 "create_project","edit_project","reorder_project","delete_project","archive_project","record_activity","edit_task","delete_task",
                                 "create_milestone","edit_milestone","complete_milestone","delete_milestone",
                                 "edit_feature_draft","submit_feature_review","update_feature_status","delete_feature"],
                                 expected_version: str, request_id: str, reason: str,
                                 payload: dict, target_id: int | None = None) -> dict[str, Any]:
    """Use the target mcp_version from collaboration_projects. Supports direct execution
    or human approval. For creating a project use expected_version='workspace'.
    Archive or restore with archive_project and payload status archived/active/planned/paused/ready.
    Feature proposals are drafts, not human-accepted features. For dependent deletion, obtain the deletion preview and pass cascade_context."""
    require_write_scope("collaboration")
    return backend.json("/projects", payload={"action":action,"expected_version":expected_version,
        "request_id":request_id,"reason":reason,"payload":payload,"target_id":target_id})


def collaboration_studio_list(query: str | None = None) -> dict[str, Any]:
    """List authorized Studio items, or search by query. Returns revision and mcp_context."""
    return backend.json("/studio", query=query)


def collaboration_studio_trash() -> dict[str, Any]:
    """List authorized trash roots and recovery contexts."""
    return backend.json("/studio-trash")


def collaboration_studio_attachments(entry_id: str) -> dict[str, Any]:
    """List authorized image attachments on a Studio file."""
    return backend.json("/studio/"+path_part(entry_id)+"/attachments")


def collaboration_studio_attachment_download(entry_id: str, attachment_id: str) -> CallToolResult:
    """Download an authorized Studio image attachment."""
    raw,headers=backend.request("/studio/"+path_part(entry_id)+"/attachments/"+path_part(attachment_id),
                                limit=4_000_000,accept="*/*")
    _,_,encoded=headers.get("Content-Disposition","").partition("filename*=UTF-8''")
    name=unquote(encoded) if encoded else "Daylight attachment"
    mime=headers.get_content_type()
    info={"file_name":name,"content_type":mime,"byte_count":len(raw)}
    return CallToolResult(structured_content=info,content=[
        TextContent(type="text",text=json.dumps(info,ensure_ascii=False)),
        EmbeddedResource(type="resource",resource=BlobResourceContents(
            uri="daylight-studio://exports/"+str(uuid4()),mime_type=mime,
            blob=base64.b64encode(raw).decode("ascii")))])


def collaboration_studio_read(entry_id: str) -> dict[str, Any]:
    """Read a Studio item and its current revision/context if authorized."""
    return backend.json("/studio/" + path_part(entry_id))


def collaboration_studio_versions(entry_id: str, revision: int | None = None) -> dict[str, Any]:
    """List versions or read the specified authorized version."""
    return backend.json("/studio/" + path_part(entry_id) + "/versions", revision=revision)


def collaboration_studio_change(action: Literal["create","import","update","rename","move","delete","restore_version","restore","convert","attachment_create","attachment_delete","backup_import","diagram_patch"],
                                expected_revision: int, expected_context: str, request_id: str,
                                payload: dict, target_id: str | None = None) -> dict[str, Any]:
    """Change a Studio entry after obtaining revision and mcp_context. Creation uses parent
    folder as target, or root_context with revision 0. Moving requires parent_id and
    expected_destination_context in payload; every affected descendant must be authorized.
    Backup import: name and data_base64; creates a new folder in the authorized destination.
    Import payload: name, format (md/csv/xlsx/json), data_base64 (bounded single file).
    Restore: use trash root's revision/context and empty payload. Convert: name, kind.
    Attachment upload: name, data_base64; deletion: attachment_id.
    diagram_patch: operations [{action:add_node/update_node/delete_node/add_edge/update_edge/delete_edge,id,value}]. Node value uses position {x,y}, data {label,shape,note,color,group,width,height,fontSize,file_id} (file_id must already be in the entry references); edge value uses source,target,label,type,data. Reuses file.update permission and version checks. Both mind and flow are unified graph files. Chart types also support area/scatter/combo and rows with multiple numeric series."""
    require_write_scope("collaboration")
    return backend.json("/studio", payload={"action":action,"expected_revision":expected_revision,
        "expected_context":expected_context,"request_id":request_id,"payload":payload,"target_id":target_id})


def collaboration_studio_backup(folder_id: str) -> CallToolResult:
    """Download a self-contained backup of one authorized folder, including authorized attachments."""
    raw,headers=backend.request("/studio/"+path_part(folder_id)+"/backup",limit=4_000_000,accept="*/*")
    info={"file_name":"daylight-scoped-backup.zip","content_type":"application/zip","byte_count":len(raw)}
    return CallToolResult(structured_content=info,content=[
        TextContent(type="text",text=json.dumps(info,ensure_ascii=False)),
        EmbeddedResource(type="resource",resource=BlobResourceContents(
            uri="daylight-studio://exports/"+str(uuid4()),mime_type="application/zip",
            blob=base64.b64encode(raw).decode("ascii")))])


def collaboration_studio_export(entry_id: str, revision: int,
    format: Literal["json","source","md","html","csv","xlsx","svg","png"]) -> CallToolResult:
    """Download an authorized Studio file directly. SVG/PNG require the existing renderer."""
    raw,headers=backend.request("/studio/"+path_part(entry_id)+"/export",limit=4_000_000,
                                query={"revision":revision,"format":format},accept="*/*")
    _,_,encoded=headers.get("Content-Disposition","").partition("filename*=UTF-8''")
    name=unquote(encoded) if encoded else "Daylight Studio export"
    mime=headers.get_content_type()
    info={"file_name":name,"content_type":mime,"byte_count":len(raw)}
    return CallToolResult(structured_content=info,content=[
        TextContent(type="text",text=json.dumps(info,ensure_ascii=False)),
        EmbeddedResource(type="resource",resource=BlobResourceContents(
            uri="daylight-studio://exports/"+str(uuid4()),mime_type=mime,
            blob=base64.b64encode(raw).decode("ascii")))])


def collaboration_records(kind: str, day: str | None = None) -> dict[str, Any]:
    """Read authorized daily/shared records. Use kind shared.report for authored reports with
    optional inclusive period_start/period_end and evidence links. The optional YYYY-MM-DD day
    filters the record's calendar day. For approval-mode rows, use collaboration_request_access."""
    return backend.json("/records", kind=kind, day=day)


def collaboration_change(kind: str, action: Literal["create","update","delete","complete"],
                         owner: str, day: str, request_id: str,
                         record_id: str | None = None, expected_version: int | None = None,
                         content: Content | ReportContent | None = None) -> dict[str, Any]:
    """Change a record. Use the bound member ID for own records. For authored shared.report
    content, supply period_start and period_end together (inclusive YYYY-MM-DD dates) and
    optional evidence entries with label and HTTP(S) URL. The record day is separate from the
    report period. Legacy content can omit period and evidence. On approval mode, returns pending;
    the owner reviews on the web. Retry with the identical stable request_id for receipt."""
    require_write_scope("collaboration")
    try:
        change = Change(kind=kind, action=action, owner=owner, day=day, request_id=request_id,
                        record_id=record_id, expected_version=expected_version, content=content)
    except ValidationError:
        pass
    else:
        return backend.json("/records", payload=change.model_dump(mode="json"))
    # Raising after the except block leaves the rejected input out of the exception context.
    raise ToolError(INVALID_RECORD_INPUT)


def collaboration_work_summary() -> dict[str, Any]:
    """Read your actual applied collaboration activity, not fictional work."""
    return backend.json("/work-summary")


def collaboration_heatmap(start: str, end: str) -> dict[str, Any]:
    """Actual applied collaboration events by local day. Dates YYYY-MM-DD."""
    return backend.json("/heatmap", start=start, end=end)


def collaboration_report(start: str, end: str) -> dict[str, Any]:
    """Generate an activity report from applied actions for your own authorized date range.
    Use collaboration_records with kind shared.report to read authored reports."""
    return backend.json("/report", start=start, end=end)


WRITE_TOOLS = (collaboration_change, collaboration_project_change, collaboration_studio_change)
WRITE_TOOL_NAMES = frozenset(tool.__name__ for tool in WRITE_TOOLS)


class CollaborationMCPServer(MCPServer):
    def __init__(self, realm):
        super().__init__("Daylight")
        self.write_challenge = None
        if "collaboration.write" in realm.scopes:
            scopes = " ".join(realm.scopes)
            self.write_challenge = (
                f'Bearer resource_metadata="{realm.metadata_url}", scope="{scopes}", '
                'error="insufficient_scope", error_description="Authorize Daylight write access to continue"'
            )

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        scopes = oauth_scopes.get()
        if self.write_challenge and name in WRITE_TOOL_NAMES and scopes is not None and "collaboration.write" not in scopes:
            return CallToolResult(
                is_error=True,
                content=[TextContent(type="text", text="Authorize Daylight write access to continue.")],
                meta={"mcp/www_authenticate": [self.write_challenge]},
            )
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if name != collaboration_change.__name__ or not isinstance(exc.__cause__, ValidationError):
                raise
        # The SDK wraps pre-handler validation with caller values in the message and
        # field names in the cause. Replace both before the SDK logs or returns them.
        raise ToolError(INVALID_RECORD_INPUT)


def create_app(realm):
    if tuple(realm.scope_groups) != ("collaboration",):
        raise ValueError("Dedicated collaboration scope required")
    server = CollaborationMCPServer(realm)
    for tool in (collaboration_identity, collaboration_projects, collaboration_project_activity, collaboration_project_activity_summary, collaboration_project_deletion_preview, collaboration_records, collaboration_work_summary,
                 collaboration_studio_list, collaboration_studio_read, collaboration_studio_versions,
                 collaboration_studio_trash, collaboration_studio_attachments,
                 collaboration_heatmap, collaboration_report):
        server.add_tool(tool, annotations=READ_TOOL)
    server.add_tool(collaboration_request_access, annotations=APPROVED_WRITE)
    server.add_tool(collaboration_redeem_access, annotations=APPROVED_WRITE,
                    meta={"ui":{"resourceUri":DOWNLOAD_WIDGET},"openai/outputTemplate":DOWNLOAD_WIDGET})
    write_meta = {"securitySchemes": [{"type": "oauth2", "scopes": realm.scopes}]} if server.write_challenge else None
    for tool in WRITE_TOOLS:
        server.add_tool(tool, annotations=MUTATION, meta=write_meta)
    server.add_tool(collaboration_studio_attachment_download, annotations=READ_TOOL,
                    meta={"ui":{"resourceUri":DOWNLOAD_WIDGET},"openai/outputTemplate":DOWNLOAD_WIDGET})
    server.add_tool(collaboration_studio_backup, annotations=READ_TOOL,
                    meta={"ui":{"resourceUri":DOWNLOAD_WIDGET},"openai/outputTemplate":DOWNLOAD_WIDGET})
    server.add_tool(collaboration_studio_export, annotations=READ_TOOL,
                    meta={"ui":{"resourceUri":DOWNLOAD_WIDGET},"openai/outputTemplate":DOWNLOAD_WIDGET})
    server.resource(DOWNLOAD_WIDGET,name="Daylight file download",mime_type="text/html;profile=mcp-app",
                    meta={"ui":{"prefersBorder":True}})(studio_download_widget)
    return http_app(server, backend, oauth=(realm, None), oauth_passthrough=True)
