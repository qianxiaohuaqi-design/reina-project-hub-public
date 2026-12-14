"""Private project MCP approvals, independent of Studio and the V0.4 adapter."""

import hashlib
import hmac
import json
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent_api import (
    AgentFeatureDraft, AgentNextStep, AgentRequest, AgentStatus, AgentTask,
    history_data, public_heatmap, snapshot_data, write_agent_change,
)
from app.storage import connection, utcnow


AGENT_PREFIX = '/api/project-mcp'
REVIEW_PREFIX = '/api/project-mcp-review'
Action = Literal['create_task', 'change_task_status', 'update_next_step', 'propose_feature']
Id = Annotated[int, Field(gt=0, le=2**63 - 1)]
RequestId = Annotated[str, Field(pattern=r'^[A-Za-z0-9._:-]{12,100}$')]
Hash = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
PREVIEW_SECONDS = 600
WRITE_MODELS = {
    'create_task': AgentTask, 'change_task_status': AgentStatus,
    'update_next_step': AgentNextStep, 'propose_feature': AgentFeatureDraft,
}


def init_project_mcp(db):
    if not _configured():
        return
    db.executescript('''
        CREATE TABLE IF NOT EXISTS project_mcp_principals (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            can_propose INTEGER NOT NULL, enabled INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_mcp_operations (
            preview_id TEXT PRIMARY KEY, principal_id TEXT NOT NULL REFERENCES project_mcp_principals(id),
            request_id TEXT NOT NULL, payload_hash TEXT NOT NULL, proposal TEXT NOT NULL,
            before_json TEXT NOT NULL, state TEXT NOT NULL, expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL, result TEXT, UNIQUE(principal_id, request_id)
        );
        CREATE INDEX IF NOT EXISTS project_mcp_operations_state ON project_mcp_operations(state, expires_at);
        CREATE TABLE IF NOT EXISTS project_mcp_audit (
            id INTEGER PRIMARY KEY, principal_id TEXT NOT NULL, preview_id TEXT,
            actor TEXT NOT NULL, event TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_mcp_revisions (
            kind TEXT NOT NULL, entity_id INTEGER NOT NULL, revision INTEGER NOT NULL,
            PRIMARY KEY(kind, entity_id)
        );
    ''')
    for table in ('projects', 'tasks'):
        for event, row in (('INSERT', 'NEW'), ('UPDATE', 'NEW'), ('DELETE', 'OLD')):
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS project_mcp_{table}_{event.lower()}
                AFTER {event} ON {table} BEGIN
                    INSERT INTO project_mcp_revisions VALUES('{table}', {row}.id, 1)
                    ON CONFLICT(kind, entity_id) DO UPDATE SET revision=revision+1;
                END''')


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Register(Strict):
    name: str = Field(min_length=1, max_length=100)
    can_propose: bool = False


class PrincipalState(Strict):
    enabled: bool


class Prepare(AgentRequest):
    model_config = ConfigDict(extra='forbid', strict=True)
    action: Action
    target_id: Id | None = None
    expected_version: Hash | Literal['unassigned']
    payload: dict


class Apply(Strict):
    preview_id: str = Field(min_length=1, max_length=80)
    request_id: RequestId


class Decision(Strict):
    payload_hash: Hash
    approve: bool


def _configured():
    return os.getenv('DAYLIGHT_PROJECT_MCP_ENABLED', '').casefold() == 'true'


def _enabled():
    if not _configured():
        raise HTTPException(404, 'Project MCP is disabled')


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


@contextmanager
def _write():
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        yield db


def _principal(db, request, *, propose=False):
    if os.getenv("DAYLIGHT_COLLABORATION_ENABLED", "").casefold() == "true":
        raise HTTPException(403, "Legacy machine access is disabled in collaboration mode")
    header = request.headers.get('Authorization', '')
    if not re.fullmatch(r'Bearer dlp_[\w-]{43}', header, flags=re.ASCII):
        raise HTTPException(401, 'Project MCP bearer required', headers={'WWW-Authenticate': 'Bearer'})
    principal = db.execute('SELECT * FROM project_mcp_principals WHERE enabled=1 AND token_hash=?', (_digest(header[7:]),)).fetchone()
    if principal is None:
        raise HTTPException(401, 'Project MCP identity unavailable', headers={'WWW-Authenticate': 'Bearer'})
    if propose and not principal['can_propose']:
        raise HTTPException(403, 'Project proposals are not granted')
    return principal


def _mutation(proposal):
    payload = proposal['payload']
    if {'request_id', 'reason'} & payload.keys():
        raise HTTPException(422, 'Use request_id and reason at the proposal level')
    try:
        req = WRITE_MODELS[proposal['action']].model_validate({
            **payload, 'request_id': proposal['request_id'], 'reason': proposal['reason'],
        }, strict=True)
    except ValidationError:
        raise HTTPException(422, 'Invalid project operation payload') from None
    if not req.reason.strip() or (hasattr(req, 'title') and not req.title.strip()):
        raise HTTPException(422, 'Project task title and reason must be meaningful')
    if proposal['action'] == 'create_task':
        if proposal['target_id'] != req.project_id:
            raise HTTPException(422, 'Task project_id must match target_id')
    elif proposal['target_id'] is None:
        raise HTTPException(422, 'A project or task target is required')
    return req


def _target(db, proposal):
    action, target_id = proposal['action'], proposal['target_id']
    if target_id is None:
        return 'unassigned', {}
    table = 'tasks' if action == 'change_task_status' else 'projects'
    item = db.execute(f'SELECT * FROM {table} WHERE id=?', (target_id,)).fetchone()
    if item is None:
        raise HTTPException(404, 'Project MCP target unavailable')
    before = {key: item[key] for key in ('id', 'title', 'status') if key in item.keys()} if table == 'tasks' else {
        'id': item['id'], 'name': item['name'], 'next_step': item['next_step'],
    }
    return _version(db, table, dict(item)), before


def _version(db, table, item):
    stored = db.execute('SELECT revision FROM project_mcp_revisions WHERE kind=? AND entity_id=?', (table, item['id'])).fetchone()
    return _digest(_json([stored['revision'] if stored else 0, item]))


def _audit(db, principal_id, event, actor, preview_id=None):
    db.execute('INSERT INTO project_mcp_audit(principal_id,preview_id,actor,event,created_at) VALUES(?,?,?,?,?)',
               (principal_id, preview_id, actor, event, utcnow()))


def _get(db, preview_id, principal_id=None):
    operation = db.execute('''SELECT * FROM project_mcp_operations WHERE preview_id=?
        AND (? IS NULL OR principal_id=?)''', (preview_id, principal_id, principal_id)).fetchone()
    if operation is None:
        raise HTTPException(404, 'Project preview unavailable')
    return operation


def _state(operation):
    if operation['state'] in ('approved', 'pending') and operation['expires_at'] <= utcnow():
        return 'expired'
    return operation['state']


def _view(operation):
    return {key: operation[key] for key in ('preview_id', 'principal_id', 'request_id', 'payload_hash', 'expires_at')} | {
        'state': _state(operation), 'proposal': json.loads(operation['proposal']), 'before': json.loads(operation['before_json']),
    }


def _record(db, operation, state, actor):
    db.execute('UPDATE project_mcp_operations SET state=? WHERE preview_id=?', (state, operation['preview_id']))
    _audit(db, operation['principal_id'], state, actor, operation['preview_id'])


def attach_project_mcp(app, require_user):
    agent = APIRouter(prefix=AGENT_PREFIX, dependencies=[Depends(_enabled)])
    human = APIRouter(prefix=REVIEW_PREFIX, dependencies=[Depends(require_user), Depends(_enabled)])

    @agent.get('/identity')
    def identity(request: Request):
        with connection() as db:
            item = _principal(db, request)
            return {'id': item['id'], 'can_propose': bool(item['can_propose'])}

    @agent.get('/snapshot')
    def snapshot(request: Request, project_id: Id | None = None):
        with connection() as db:
            db.execute('BEGIN')
            _principal(db, request)
            data = snapshot_data(db, project_id)
            for group in ('projects', 'tasks'):
                data[group] = [item | {'mcp_version': _version(db, group, item)} for item in data[group]]
            return data

    @agent.get('/history')
    def history(request: Request, project_id: Id | None = None):
        with connection() as db:
            _principal(db, request)
            return {'items': history_data(db, project_id)}

    @agent.get('/heatmap')
    def heatmap(request: Request, start: str, end: str):
        with connection() as db:
            _principal(db, request)
        return public_heatmap(start, end)

    @agent.post('/prepare', status_code=201)
    def prepare(request: Request, req: Prepare):
        proposal = req.model_dump(mode='json')
        mutation = _mutation(proposal)
        proposal['payload'] = mutation.model_dump(mode='json', exclude={'request_id', 'reason'})
        raw = _json(proposal)
        fingerprint = _digest(raw)
        with _write() as db:
            principal = _principal(db, request, propose=True)['id']
            previous = db.execute('SELECT * FROM project_mcp_operations WHERE principal_id=? AND request_id=?',
                                  (principal, req.request_id)).fetchone()
            if previous is not None:
                if not hmac.compare_digest(previous['payload_hash'], fingerprint):
                    raise HTTPException(409, 'Request ID is already bound to a different proposal')
                return _view(previous)
            version, before = _target(db, proposal)
            if not hmac.compare_digest(version, req.expected_version):
                raise HTTPException(409, 'Project or task changed; reread before preparing')
            count = db.execute('''SELECT COUNT(CASE WHEN principal_id=? THEN 1 END), COUNT(*) FROM project_mcp_operations
                                WHERE state IN ('pending', 'approved') AND expires_at>?''', (principal, utcnow())).fetchone()
            if count[0] >= 50 or count[1] >= 500:
                raise HTTPException(429, 'Too many open project proposals')
            preview_id = str(uuid4())
            expires = (datetime.now(timezone.utc) + timedelta(seconds=PREVIEW_SECONDS)).isoformat(timespec='seconds')
            db.execute('INSERT INTO project_mcp_operations VALUES(?,?,?,?,?,?,?,?,?,NULL)',
                       (preview_id, principal, req.request_id, fingerprint, raw, _json(before), 'pending', expires, utcnow()))
            _audit(db, principal, 'prepared', 'connector', preview_id)
            return _view(_get(db, preview_id))

    @agent.post('/apply')
    def apply(request: Request, req: Apply):
        with _write() as db:
            principal = _principal(db, request, propose=True)['id']
            op = _get(db, req.preview_id, principal)
            if op['request_id'] != req.request_id:
                raise HTTPException(409, 'Request ID does not match the project preview')
            state = _state(op)
            if state == 'applied':
                return {'result': json.loads(op['result']), 'replayed': True}
            if state == 'conflict':
                raise HTTPException(409, 'Project or task changed; prepare again')
            if state != 'approved':
                raise HTTPException(410 if state == 'expired' else 403, 'Current human approval is required')
            proposal = json.loads(op['proposal'])
            try:
                version, _ = _target(db, proposal)
            except HTTPException as error:
                if error.status_code != 404:
                    raise
                version = 'missing'
            if not hmac.compare_digest(version, proposal['expected_version']):
                _record(db, op, 'conflict', 'connector')
            else:
                internal_id = 'project-mcp:' + _digest(principal + ':' + req.request_id)
                mutation = _mutation(proposal).model_copy(update={'request_id': internal_id})
                result = write_agent_change(db, proposal['action'], mutation, 'agent:project-mcp:' + principal, proposal['target_id'])
                result['request_id'] = req.request_id
                db.execute('UPDATE project_mcp_operations SET result=? WHERE preview_id=?', (_json(result), op['preview_id']))
                _record(db, op, 'applied', 'connector')
                return {'result': result, 'replayed': False}
        raise HTTPException(409, 'Project or task changed after review; prepare again')

    @human.get('/principals')
    def principals():
        with connection() as db:
            return {'items': [dict(p) for p in db.execute('''SELECT id,name,can_propose,enabled,created_at
                FROM project_mcp_principals ORDER BY enabled DESC, created_at DESC, id DESC LIMIT 100''')]}

    @human.post('/principals', status_code=201)
    def register(req: Register):
        if not req.name.strip():
            raise HTTPException(422, 'A connector name is required')
        token, pid = 'dlp_' + secrets.token_urlsafe(32), str(uuid4())
        with _write() as db:
            if db.execute('SELECT COUNT(*) FROM project_mcp_principals WHERE enabled=1').fetchone()[0] >= 50:
                raise HTTPException(429, 'Too many active project connectors')
            db.execute('INSERT INTO project_mcp_principals VALUES(?,?,?,?,1,?)', (pid, req.name.strip(), _digest(token), int(req.can_propose), utcnow()))
            _audit(db, pid, 'registered', 'human')
        return {'id': pid, 'token': token, 'can_propose': req.can_propose}

    @human.post('/principals/{principal_id}')
    def set_principal(principal_id: str, req: PrincipalState):
        with _write() as db:
            principal = db.execute('SELECT enabled FROM project_mcp_principals WHERE id=?', (principal_id,)).fetchone()
            if principal is None:
                raise HTTPException(404, 'Project connector unavailable')
            if req.enabled and not principal['enabled'] and db.execute(
                    'SELECT COUNT(*) FROM project_mcp_principals WHERE enabled=1').fetchone()[0] >= 50:
                raise HTTPException(429, 'Too many active project connectors')
            db.execute('UPDATE project_mcp_principals SET enabled=? WHERE id=?', (int(req.enabled), principal_id))
            if not req.enabled:
                db.execute("UPDATE project_mcp_operations SET state='revoked' WHERE principal_id=? AND state IN ('approved','pending')", (principal_id,))
            _audit(db, principal_id, 'enabled' if req.enabled else 'revoked', 'human')
        return {'id': principal_id, 'enabled': req.enabled}

    @human.get('/operations')
    def operations(state: Literal['active', 'pending', 'approved', 'recent'] = 'active',
                   offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
                   limit: Annotated[int, Query(ge=1, le=100)] = 50):
        clauses = {
            'active': ("WHERE state IN ('pending','approved') AND expires_at>?", (utcnow(),)),
            'pending': ("WHERE state='pending' AND expires_at>?", (utcnow(),)),
            'approved': ("WHERE state='approved' AND expires_at>?", (utcnow(),)),
            'recent': ('', ()),
        }
        where, params = clauses[state]
        with connection() as db:
            items = db.execute(f'''SELECT * FROM project_mcp_operations {where}
                ORDER BY created_at DESC, preview_id DESC LIMIT ? OFFSET ?''', (*params, limit + 1, offset)).fetchall()
            return {'items': [_view(item) for item in items[:limit]], 'next_offset': offset + limit if len(items) > limit else None}

    @human.post('/operations/{preview_id}')
    def decide(preview_id: str, req: Decision):
        with _write() as db:
            op = _get(db, preview_id)
            if not hmac.compare_digest(op['payload_hash'], req.payload_hash):
                raise HTTPException(409, 'Displayed proposal is stale')
            state = _state(op)
            if state not in ('pending', 'approved'):
                raise HTTPException(410 if state == 'expired' else 409, 'Project preview is closed')
            if req.approve:
                principal = db.execute('SELECT enabled,can_propose FROM project_mcp_principals WHERE id=?', (op['principal_id'],)).fetchone()
                if not principal or not principal['enabled'] or not principal['can_propose']:
                    raise HTTPException(403, 'Project connector is disabled')
                proposal = json.loads(op['proposal'])
                if _target(db, proposal)[0] != proposal['expected_version']:
                    raise HTTPException(409, 'Project or task changed before review')
                if state == 'approved':
                    return _view(op)
            _record(db, op, 'approved' if req.approve else 'rejected', 'human')
            return _view(_get(db, preview_id))

    @human.get('/audit')
    def audit(before: Id | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 50):
        with connection() as db:
            items = [dict(row) for row in db.execute('''SELECT * FROM project_mcp_audit
                WHERE (? IS NULL OR id<?) ORDER BY id DESC LIMIT ?''', (before, before, limit + 1))]
            return {'items': items[:limit], 'next_cursor': items[limit - 1]['id'] if len(items) > limit else None}

    app.include_router(agent)
    app.include_router(human)
