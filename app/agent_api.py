"""Optional least-privilege agent API: disabled unless two secrets are configured.

No cookie access, no delete operation, no acceptance grants, no AI credential in Git.
Read and write tokens are independent; every write has an idempotency key and audit.
"""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.storage import connection, utcnow
from app.engagement import write_activity, heatmap_data, validate_day


def token_scope(request: Request, require_write=False):
    if os.getenv("DAYLIGHT_COLLABORATION_ENABLED", "").casefold() == "true":
        raise HTTPException(403, "Legacy machine access is disabled in collaboration mode")
    configured = {
        "read": os.getenv("DAYLIGHT_AGENT_READ_TOKEN", ""),
        "write": os.getenv("DAYLIGHT_AGENT_WRITE_TOKEN", ""),
    }
    # Both secrets must exist and differ: never accidentally grant unrestricted mode.
    if not all(len(v) >= 32 for v in configured.values()) or configured['read'] == configured['write']:
        raise HTTPException(404, "Agent integration is disabled")
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer ") or len(auth) > 512:
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    submitted = auth[7:].strip()
    read_match = hmac.compare_digest(hashlib.sha256(submitted.encode()).digest(),hashlib.sha256(configured['read'].encode()).digest())
    write_match = hmac.compare_digest(hashlib.sha256(submitted.encode()).digest(),hashlib.sha256(configured['write'].encode()).digest())
    if require_write and not write_match:
        raise HTTPException(403, "Write access required")
    if not (read_match or write_match):
        raise HTTPException(401, "Invalid token", headers={"WWW-Authenticate": "Bearer"})
    return "agent:write" if write_match else "agent:read"


def allow_read(request:Request): return token_scope(request,False)
def allow_write(request:Request): return token_scope(request,True)


def need_project(db, project_id):
    p = db.execute("SELECT id,name FROM projects WHERE id=?",(project_id,)).fetchone()
    if p is None: raise HTTPException(404, "Project not found")
    return dict(p)


def row(x): return dict(x) if x is not None else None


def payload_fingerprint(payload):
    return hashlib.sha256(json.dumps(payload.model_dump(mode='json'),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def response_for(db, request_id, action, payload):
    r=db.execute("SELECT action,payload_hash,response_json FROM agent_requests WHERE idempotency_key=?",(request_id,)).fetchone()
    if not r: return None
    if r['action'] != action or r['payload_hash'] != payload_fingerprint(payload):
        raise HTTPException(409,"This request_id was already used for a different operation or payload")
    return json.loads(r['response_json'])


def save_response(db, request_id, action, payload, response):
    db.execute("INSERT INTO agent_requests(idempotency_key,action,payload_hash,response_json,created_at) VALUES(?,?,?,?,?)",
               (request_id, action, payload_fingerprint(payload), json.dumps(response, ensure_ascii=False), utcnow()))


class AgentRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id: str = Field(min_length=12,max_length=100)
    reason: str = Field(min_length=12,max_length=1200)
    @field_validator('request_id')
    @classmethod
    def request_id_format(cls,v):
        if not re.fullmatch(r'[A-Za-z0-9._:-]+',v):
            raise ValueError('request_id must be a stable ASCII identifier')
        return v


class AgentTask(AgentRequest):
    title: str=Field(min_length=1,max_length=180)
    description: str=Field(default='',max_length=2000)
    project_id: int|None=Field(default=None,ge=1)
    plan_date: str|None=None
    due_date: str|None=None
    priority: Literal['low','medium','high']='medium'
    @field_validator('plan_date','due_date')
    @classmethod
    def date_valid(cls,v):
        return validate_day(v) if v else None


class AgentStatus(AgentRequest):
    status: Literal['todo','doing','done']


class AgentNextStep(AgentRequest):
    next_step: str=Field(min_length=1,max_length=600)


class AgentFeatureDraft(AgentRequest):
    title: str=Field(min_length=1,max_length=180)
    description: str=Field(default='',max_length=2000)
    acceptance_criteria: str=Field(default='',max_length=2000)
    source_note: str=Field(min_length=1,max_length=800)


def snapshot_data(db, project_id=None):
    if project_id is not None:
        need_project(db, project_id)
    args = (project_id,) if project_id is not None else ()
    project_filter = ' WHERE id=?' if args else ''
    item_filter = ' WHERE project_id=?' if args else ''
    return {
        'projects': [row(r) for r in db.execute('SELECT * FROM projects' + project_filter + ' ORDER BY position,id', args)],
        'tasks': [row(r) for r in db.execute('SELECT * FROM tasks' + item_filter + ' ORDER BY id DESC LIMIT 200', args)],
        'milestones': [row(r) for r in db.execute('SELECT * FROM milestones' + item_filter + ' ORDER BY id DESC LIMIT 200', args)],
        'features': [row(r) for r in db.execute('SELECT * FROM features' + item_filter + ' ORDER BY id DESC LIMIT 300', args)],
        'warning': 'AI-proposed drafts are unapproved. Only human-accepted features count toward progress.',
    }


def history_data(db, project_id=None):
    if project_id is not None:
        need_project(db, project_id)
    args = (project_id,) if project_id is not None else ()
    where = " WHERE entity_type!='daily_note'" + (' AND project_id=?' if args else '')
    return [row(r) for r in db.execute('SELECT * FROM activities' + where + ' ORDER BY id DESC LIMIT 100', args)]


def public_heatmap(start, end):
    # Use aggregate work counts only. Never load the private notes of the web calendar.
    try:
        return heatmap_data(validate_day(start), validate_day(end), include_private_notes=False)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def write_agent_change(db, kind, req, actor, target_id=None):
    """Apply a validated change inside the caller's existing write transaction."""
    action = {
        'create_task': 'create-task', 'change_task_status': f'task-status:{target_id}',
        'update_next_step': f'next-step:{target_id}', 'propose_feature': f'feature-draft:{target_id}',
    }[kind]
    existing = response_for(db, req.request_id, action, req)
    if existing is not None:
        return existing
    now = utcnow()
    result = {'request_id': req.request_id}
    if kind == 'create_task':
        if req.project_id is not None:
            need_project(db, req.project_id)
        cursor = db.execute('''INSERT INTO tasks(title,description,project_id,status,priority,due_date,plan_date,completed_at,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)''', (req.title.strip(), req.description, req.project_id, 'todo', req.priority,
                                              req.due_date, req.plan_date, None, now, now))
        write_activity(db, req.project_id, 'task', cursor.lastrowid, 'created', actor=actor,
                       detail=f'{req.title} · 来源：{req.reason}')
        result['task'] = row(db.execute('SELECT * FROM tasks WHERE id=?', (cursor.lastrowid,)).fetchone())
    elif kind == 'change_task_status':
        task = db.execute('SELECT * FROM tasks WHERE id=?', (target_id,)).fetchone()
        if task is None:
            raise HTTPException(404, 'Task not found')
        result['unchanged'] = task['status'] == req.status
        if not result['unchanged']:
            completed = now if req.status == 'done' else None
            db.execute('UPDATE tasks SET status=?,completed_at=?,updated_at=? WHERE id=?', (req.status, completed, now, target_id))
            event = 'completed' if req.status == 'done' else 'reopened' if task['status'] == 'done' else 'status_changed'
            write_activity(db, task['project_id'], 'task', target_id, event, actor=actor,
                           detail=f'{task["status"]} → {req.status} · 依据：{req.reason}')
        result['task'] = row(db.execute('SELECT * FROM tasks WHERE id=?', (target_id,)).fetchone())
    elif kind == 'update_next_step':
        need_project(db, target_id)
        db.execute('UPDATE projects SET next_step=?,updated_at=? WHERE id=?', (req.next_step, now, target_id))
        write_activity(db, target_id, 'project', target_id, 'next_step_updated', actor=actor,
                       detail=f'{req.next_step} · 来源：{req.reason}')
        result.update(project_id=target_id, next_step=req.next_step)
    else:
        need_project(db, target_id)
        position = db.execute('SELECT COALESCE(MAX(position),-1)+1 FROM features WHERE project_id=?', (target_id,)).fetchone()[0]
        cursor = db.execute('''INSERT INTO features(project_id,milestone_id,title,description,acceptance_criteria,status,evidence_url,acceptance_note,accepted_at,position,created_at,updated_at)
            VALUES(?,NULL,?,?,?,'draft','','',NULL,?,?,?)''',
                            (target_id, req.title, req.description, req.acceptance_criteria, position, now, now))
        write_activity(db, target_id, 'feature', cursor.lastrowid, 'proposed', actor=actor,
                       detail=f'{req.title} · 来源：{req.source_note} · 原因：{req.reason}')
        result.update(feature=row(db.execute('SELECT * FROM features WHERE id=?', (cursor.lastrowid,)).fetchone()),
                      requires_human_review=True)
    save_response(db, req.request_id, action, req, result)
    return result


def attach_agent_routes(app):
    def direct_write(kind, req, actor, target_id=None):
        with connection() as db:
            db.execute('BEGIN IMMEDIATE')
            return write_agent_change(db, kind, req, actor, target_id)

    # All of these routes require bearer tokens; browser sessions are not accepted.
    @app.get('/api/agent/snapshot')
    def agent_snapshot(project_id: int|None=None, actor: str=Depends(allow_read)):
        with connection() as db:
            return snapshot_data(db, project_id)

    @app.get('/api/agent/history')
    def agent_history(project_id:int|None=None, actor:str=Depends(allow_read)):
        with connection() as db:
            return history_data(db, project_id)

    @app.get('/api/agent/heatmap')
    def agent_heatmap(start:str,end:str,actor:str=Depends(allow_read)):
        return public_heatmap(start, end)

    @app.post('/api/agent/tasks',status_code=201)
    def agent_new_task(req:AgentTask,actor:str=Depends(allow_write)):
        return direct_write('create_task', req, actor)

    @app.post('/api/agent/tasks/{task_id}/status')
    def agent_task_status(task_id:int,req:AgentStatus,actor:str=Depends(allow_write)):
        return direct_write('change_task_status', req, actor, task_id)

    @app.post('/api/agent/projects/{project_id}/next-step')
    def agent_next_step(project_id:int,req:AgentNextStep,actor:str=Depends(allow_write)):
        return direct_write('update_next_step', req, actor, project_id)

    @app.post('/api/agent/projects/{project_id}/feature-drafts',status_code=201)
    def agent_draft_feature(project_id:int,req:AgentFeatureDraft,actor:str=Depends(allow_write)):
        return direct_write('propose_feature', req, actor, project_id)
