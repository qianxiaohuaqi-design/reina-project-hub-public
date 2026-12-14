"""Optional Daylight MCP stdio bridge (requires `mcp>=2`).

Safe to import without MCP installed for local REST bridge tests. This process
uses only the restricted agent API; it never opens SQLite or uses login cookies.

Configure DAYLIGHT_AGENT_URL and DAYLIGHT_AGENT_{READ,WRITE}_TOKEN in the MCP
client's secret environment, not in a project file. Use HTTPS outside loopback.
"""
import json
import os
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


def _request(path: str, payload: dict | None=None, *, write=False):
    base=os.getenv('DAYLIGHT_AGENT_URL','http://127.0.0.1:8765').rstrip('/')
    parsed=urlsplit(base)
    if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.username or parsed.password:
        raise RuntimeError('Invalid DAYLIGHT_AGENT_URL')
    if parsed.scheme=='http' and parsed.hostname not in ('127.0.0.1','localhost','::1'):
        raise RuntimeError('Refusing to send agent secrets over public HTTP')
    secret=os.getenv('DAYLIGHT_AGENT_WRITE_TOKEN' if write else 'DAYLIGHT_AGENT_READ_TOKEN','')
    if len(secret)<32:
        raise RuntimeError('Missing the required agent token')
    if not path.startswith('/api/agent/'):
        raise RuntimeError('Only restricted agent routes are allowed')
    headers={'Authorization':f'Bearer {secret}','X-Workspace-Request':'1','Accept':'application/json'}
    if payload is not None:
        headers['Content-Type']='application/json'
    req=Request(base+path,headers=headers,method='POST' if payload is not None else 'GET',
                data=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None)
    try:
        with urlopen(req,timeout=20) as res:
            return json.loads(res.read().decode())
    except HTTPError as exc:
        msg=exc.read(800).decode(errors='replace')
        raise RuntimeError(f'Daylight rejected the request (HTTP {exc.code}): {msg}') from exc
    except URLError as exc:
        raise RuntimeError('Daylight is unreachable') from exc


def _key():
    return str(uuid.uuid4())


try:
    from mcp.server import MCPServer
except ImportError:
    MCPServer = None

if MCPServer is not None:
    mcp = MCPServer('Daylight Personal Project Hub')

    @mcp.tool()
    def list_projects_and_tasks(project_id: int | None = None) -> dict:
        """Read actual Daylight projects, current tasks, feature drafts and milestones. Never guess completion."""
        path='/api/agent/snapshot'
        if project_id is not None:path+='?'+urlencode({'project_id':project_id})
        return _request(path)

    @mcp.tool()
    def recent_project_activity(project_id: int | None = None) -> list:
        """Read the chronological audit; shows whether the change was by human or agent."""
        path='/api/agent/history'
        if project_id is not None:path+='?'+urlencode({'project_id':project_id})
        return _request(path)

    @mcp.tool()
    def read_work_heatmap(start: str, end: str) -> dict:
        """Read completion counts and active project totals; no moods, stickers, or diary notes."""
        return _request('/api/agent/heatmap?'+urlencode({'start':start,'end':end}))

    @mcp.tool()
    def propose_feature_draft(project_id: int, title: str, source_note: str, reason: str,
                              description: str='', acceptance_criteria: str='') -> dict:
        """Suggest an unapproved feature based on a real discussion. It DOES NOT affect project progress."""
        return _request(f'/api/agent/projects/{project_id}/feature-drafts',
                        {'request_id':_key(),'title':title,'description':description,
                         'source_note':source_note,'reason':reason,'acceptance_criteria':acceptance_criteria},write=True)

    @mcp.tool()
    def create_project_task(title: str, reason: str, project_id: int | None=None,
                            description: str='',plan_date: str | None=None,
                            due_date: str | None=None,priority: str='medium') -> dict:
        """Create a task that the user discussed. Do not invent dates or implied commitments."""
        return _request('/api/agent/tasks',{'request_id':_key(),'reason':reason,'title':title,
            'description':description,'project_id':project_id,'plan_date':plan_date,'due_date':due_date,
            'priority':priority},write=True)

    @mcp.tool()
    def change_task_status(task_id: int, status: str, reason: str) -> dict:
        """Update a task with a source/evidence rationale. Code commits alone never prove user acceptance."""
        return _request(f'/api/agent/tasks/{task_id}/status',
                        {'request_id':_key(),'status':status,'reason':reason},write=True)

    @mcp.tool()
    def update_project_next_step(project_id: int, next_step: str, reason: str) -> dict:
        """Update only the immediate next action; does not edit the scope or acceptance status."""
        return _request(f'/api/agent/projects/{project_id}/next-step',
                        {'request_id':_key(),'next_step':next_step,'reason':reason},write=True)

if __name__=='__main__':
    if MCPServer is None:
        raise SystemExit('Missing MCP SDK: install `pip install -r requirements-mcp.txt` first')
    mcp.run(transport='stdio')
