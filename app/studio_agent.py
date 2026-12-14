"""Studio-only bearer access and a human-reviewed operation queue."""

import hashlib
import hmac
import json
import os
import secrets
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app import studio
from app.storage import connection, utcnow
from app.studio_render import GRAPHIC_KINDS, MAX_ARTIFACT, render


AGENT_PREFIX = '/api/agent/studio'
HUMAN_PREFIX = '/api/studio/agent'
PREVIEW_TTL = timedelta(minutes=10)
EXPORT_TTL = timedelta(minutes=5)
TOKEN_PREFIX = 'dls_'
PREVIEW_BYTES = 24 * 1024 * 1024
PRINCIPAL_PREVIEW_BYTES = 6 * 1024 * 1024
MAX_RECEIPTS = 4000
MAX_PRINCIPAL_RECEIPTS = 800
MAX_AUDIT = 10000
GLOBAL_EXPORT_BYTES = 32_000_000
PRINCIPAL_EXPORT_BYTES = 8_000_000
SCOPES = frozenset({'read', 'write', 'create_child', 'export'})
Scope = Literal['read', 'write', 'create_child', 'export']
FileId = Annotated[str, Field(min_length=1, max_length=100)]
RequestId = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{7,99}$')]
Revision = Annotated[int, Field(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
CellValue = Annotated[str, Field(max_length=10_000)] | int | float | bool | None


def init_studio_agent(db):
    """Install the independent Agent tables during database initialization."""
    db.executescript('''
        CREATE TABLE IF NOT EXISTS studio_agent_principals (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS studio_grants (
            principal_id TEXT NOT NULL REFERENCES studio_agent_principals(id),
            entry_id TEXT NOT NULL,
            scope TEXT NOT NULL CHECK(scope IN ('read','write','create_child','export')),
            PRIMARY KEY(principal_id, entry_id, scope)
        );
        CREATE TABLE IF NOT EXISTS studio_operations (
            preview_id TEXT NOT NULL UNIQUE,
            principal_id TEXT NOT NULL REFERENCES studio_agent_principals(id),
            request_id TEXT NOT NULL, request_hash TEXT NOT NULL, payload_hash TEXT NOT NULL,
            action TEXT NOT NULL, target_id TEXT NOT NULL, target_revision INTEGER NOT NULL,
            plan_json TEXT NOT NULL, status TEXT NOT NULL, approved_by TEXT,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL, result_json TEXT,
            PRIMARY KEY(principal_id, request_id)
        );
        CREATE INDEX IF NOT EXISTS studio_operation_queue ON studio_operations(status, created_at);
        CREATE TABLE IF NOT EXISTS studio_audit (
            id INTEGER PRIMARY KEY, operation_id TEXT, actor_id TEXT NOT NULL,
            principal_id TEXT NOT NULL, entry_id TEXT, action TEXT NOT NULL,
            before_revision INTEGER, after_revision INTEGER, reason TEXT NOT NULL,
            outcome TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS studio_agent_exports (
            id TEXT PRIMARY KEY, principal_id TEXT NOT NULL REFERENCES studio_agent_principals(id),
            entry_id TEXT NOT NULL, revision INTEGER NOT NULL, format TEXT NOT NULL, expires_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS studio_agent_export_expiry ON studio_agent_exports(expires_at);
        CREATE TABLE IF NOT EXISTS studio_agent_artifacts (
            export_id TEXT PRIMARY KEY REFERENCES studio_agent_exports(id) ON DELETE CASCADE,
            name TEXT NOT NULL, content_type TEXT NOT NULL, data BLOB NOT NULL, dependencies_json TEXT NOT NULL
        );
    ''')


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class PrincipalCreate(StrictModel):
    name: str = Field(min_length=1, max_length=120)


class PrincipalStatus(StrictModel):
    enabled: bool


class Grant(StrictModel):
    scopes: list[Scope] = Field(max_length=len(SCOPES))


class Prepare(StrictModel):
    request_id: RequestId
    action: Literal['create', 'replace', 'append_note', 'patch_note', 'patch_cells', 'restore']
    file_id: FileId | None = None
    parent_id: FileId | None = None
    expected_revision: Revision
    payload: dict
    reason: str = Field(min_length=1, max_length=500)

    @model_validator(mode='after')
    def check_target(self):
        if self.action == 'create':
            if self.parent_id is None or self.file_id is not None:
                raise ValueError('create requires parent_id only')
        elif self.file_id is None or self.parent_id is not None:
            raise ValueError('This action requires file_id only')
        if not self.reason.strip():
            raise ValueError('A reason is required')
        return self


class Child(StrictModel):
    name: str
    kind: Literal['folder', 'note', 'idea', 'sheet', 'mind', 'flow', 'board', 'gantt', 'chart']
    content: object
    references: list[FileId] = Field(default_factory=list, max_length=100)


class Replacement(StrictModel):
    content: object


class AppendNote(StrictModel):
    text: str = Field(min_length=1)


class NoteRange(StrictModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str


class Cell(StrictModel):
    r: int = Field(ge=0, le=9999)
    c: int = Field(ge=0, le=999)
    value: CellValue


class SheetPatch(StrictModel):
    sheet_id: FileId
    cells: list[Cell] = Field(min_length=1, max_length=500)


class Restore(StrictModel):
    version_id: Revision


class PrepareRestore(StrictModel):
    request_id: RequestId
    file_id: FileId
    expected_revision: Revision
    version_id: Revision
    reason: str = Field(min_length=1, max_length=500)


class Apply(StrictModel):
    preview_id: FileId
    request_id: RequestId


class Decision(StrictModel):
    payload_hash: str = Field(pattern=r'^[a-f0-9]{64}$')


class Export(StrictModel):
    file_id: FileId
    format: Literal['json', 'source', 'md', 'html', 'csv', 'xlsx', 'svg', 'png']
    revision: Revision


def _error(status, message):
    raise HTTPException(status, message)


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(',', ':'))


def _digest(value: str):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def _now():
    return datetime.now(timezone.utc)


def _expiry(ttl):
    return (_now() + ttl).isoformat()


def _expired(value):
    return _now() >= datetime.fromisoformat(value)


def _enabled():
    return os.environ.get('DAYLIGHT_STUDIO_AGENT_ENABLED', '').lower() == 'true'


def _require_enabled():
    if not _enabled():
        _error(404, 'Studio Agent is disabled')


@contextmanager
def _transaction(*, write=False):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db


def _authenticate(db, request):
    if os.getenv("DAYLIGHT_COLLABORATION_ENABLED", "").casefold() == "true":
        raise HTTPException(403, "Legacy machine access is disabled in collaboration mode")
    _require_enabled()
    auth = request.headers.get('Authorization', '')
    scheme, _, token = auth.partition(' ')
    if scheme.lower() == 'bearer' and token.startswith(TOKEN_PREFIX) and len(token) == 47:
        # Even intentional reuse of a Studio token as an old project token is refused.
        hashed = _digest(token)
        old_read = os.environ.get('DAYLIGHT_AGENT_READ_TOKEN', '')
        old_write = os.environ.get('DAYLIGHT_AGENT_WRITE_TOKEN', '')
        if not any(hmac.compare_digest(hashed, _digest(old)) for old in (old_read, old_write)):
            row = db.execute('SELECT id FROM studio_agent_principals WHERE token_hash=? AND enabled=1',
                             (hashed,)).fetchone()
            if row:
                return row['id']
    raise HTTPException(401, 'Valid Studio Agent bearer token required', headers={'WWW-Authenticate': 'Bearer'})


def _grants(db, principal_id):
    grants = {}
    for row in db.execute('SELECT entry_id, scope FROM studio_grants WHERE principal_id=?', (principal_id,)):
        grants.setdefault(row['entry_id'], set()).add(row['scope'])
    return grants


def _access(grants, file_id, scopes, *, hidden=False):
    if not scopes <= grants.get(file_id, set()):
        _error(404 if hidden else 403, 'File unavailable' if hidden else 'Studio grant required')


def _reference_ids(entry):
    ids = set(entry.get('references', []))
    if entry['kind'] == 'chart' and (source := entry['content'].get('source')):
        ids.add(source['file_id'])
    return ids


def _dependencies(db, grants, entry, scopes, *, hidden=False):
    """Check all reachable references and record their current revisions, including chart sources."""
    visited = {entry.get('id')}
    pending = _reference_ids(entry)
    revisions = {}
    while pending:
        file_id = pending.pop()
        if file_id in visited:
            continue
        visited.add(file_id)
        _access(grants, file_id, scopes, hidden=hidden)
        dependency = studio.get_entry(db, file_id)
        revisions[file_id] = dependency['revision']
        pending.update(_reference_ids(dependency) - visited)
    return revisions


def _visible(entry, grants, *, body=False):
    result = {key: val for key, val in entry.items() if body or key != 'content'}
    if 'read' not in grants.get(entry['parent_id'], ()):
        result['parent_id'] = None
    return result


def _items(items, limit, key):
    return {'items': items[:limit], 'next_cursor': items[limit - 1][key] if len(items) > limit else None}


def _entries(db, grants, *, folder_id, cursor, limit, query=None):
    if folder_id is not None:
        _access(grants, folder_id, {'read'}, hidden=True)
        if studio.get_entry(db, folder_id)['kind'] != 'folder':
            _error(404, 'Folder unavailable')
    items = []
    for file_id in sorted(grants):
        if (cursor is not None and file_id <= cursor) or 'read' not in grants[file_id]:
            continue
        try:
            entry = studio.get_entry(db, file_id)
            if folder_id is not None and entry['parent_id'] != folder_id:
                continue
            _dependencies(db, grants, entry, {'read'}, hidden=True)
        except HTTPException as exc:
            if exc.status_code == 404:
                continue
            raise
        if query is not None and query not in entry['name'].casefold():
            content = entry['content']
            if query not in (content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)).casefold():
                continue
        items.append(_visible(entry, grants))
        if len(items) > limit:
            break
    return _items(items, limit, 'id')


def _parse(model, payload):
    try:
        return model.model_validate(payload)
    except ValidationError:
        _error(422, 'Invalid fields or values for this Studio operation')


def _patch_content(db, entry, action, payload):
    content = entry['content']
    if action == 'replace':
        return {'content': _parse(Replacement, payload).content}
    if action == 'restore':
        history = studio.version_content(db, entry['id'], _parse(Restore, payload).version_id)
        return {'content': history['content'], 'references': history.get('references', [])}
    if action == 'patch_cells':
        if entry['kind'] != 'sheet':
            _error(422, 'Cell patches require a spreadsheet')
        patch = _parse(SheetPatch, payload)
        coords = {(cell.r, cell.c) for cell in patch.cells}
        if len(coords) != len(patch.cells):
            _error(422, 'Cell coordinates must be unique')
        content = deepcopy(content)
        sheet = next((sheet for sheet in content['sheets'] if sheet['id'] == patch.sheet_id), None)
        if sheet is None:
            _error(422, 'Unknown sheet_id')
        for cell in patch.cells:
            coord = f'{cell.r},{cell.c}'
            if 'cell_types' in sheet:
                sheet['cell_types'].pop(coord, None)
            if cell.value is None:
                sheet['cells'].pop(coord, None)
            else:
                sheet['cells'][coord] = cell.value
        if sheet.get('cell_types') == {}:
            del sheet['cell_types']
        return {'content': content}
    if entry['kind'] not in ('note', 'idea'):
        _error(422, 'Text patches require a note or idea')
    if action == 'append_note':
        return {'content': content + _parse(AppendNote, payload).text}
    patch = _parse(NoteRange, payload)
    if not patch.start <= patch.end <= len(content):
        _error(422, 'Text range is outside the current note')
    return {'content': content[:patch.start] + patch.text + content[patch.end:]}


def _plan(db, grants, req):
    target_id = req.parent_id if req.action == 'create' else req.file_id
    scopes = {'create_child'} if req.action == 'create' else {'read', 'write'}
    _access(grants, target_id, scopes)
    target = studio.get_entry(db, target_id)
    if target['revision'] != req.expected_revision:
        _error(409, 'Studio revision changed; prepare a new operation')
    if req.action == 'create':
        if target['kind'] != 'folder':
            _error(422, 'Child creation requires a folder')
        mutation = _parse(Child, req.payload).model_dump()
        mutation['name'] = studio.name_value(mutation['name'])
        mutation['parent_id'] = target_id
        if mutation['content'] is None and mutation['kind'] != 'folder':
            _error(422, 'File creation requires explicit content')
        if len(set(mutation['references'])) != len(mutation['references']):
            _error(422, 'Duplicate references')
        before = None
        dependencies = {}
        after = mutation
    else:
        if target['kind'] == 'folder':
            _error(422, 'Folders do not have editable content')
        before = target['content']
        dependencies = _dependencies(db, grants, target, {'read'})
        mutation = _patch_content(db, target, req.action, req.payload)
        mutation['expected_revision'] = target['revision']
        after = {**target, **mutation}

    studio.validate_content(after['kind'], after['content'])
    dependencies.update(_dependencies(db, grants, after, {'read'}))
    if after.get('id') in _reference_ids(after):
        _error(422, 'A file cannot reference itself')
    for ref in after['references']:
        if studio.get_entry(db, ref)['kind'] == 'folder':
            _error(422, 'References must target files')
    if after['kind'] == 'chart' and (source := after['content'].get('source')):
        sheet = studio.get_entry(db, source['file_id'])
        if sheet['kind'] != 'sheet' or not any(sh['id'] == source['sheet_id'] for sh in sheet['content']['sheets']):
            _error(422, 'Unknown chart source sheet')
    claims = {file_id: ['read'] for file_id in dependencies}
    claims[target_id] = sorted(scopes)
    return target_id, {
        'reason': req.reason, 'target_name': after['name'], 'target_kind': after['kind'],
        'diff': {'before': before, 'after': after['content'],
                 'references_before': target['references'] if req.file_id is not None else [],
                 'references_after': after['references']},
        'mutation': mutation, 'claims': claims, 'dependencies': dependencies,
    }


def _audit(db, actor, principal_id, action, outcome, reason, *, operation=None, entry_id=None, after=None):
    db.execute('''INSERT INTO studio_audit
        (operation_id,actor_id,principal_id,entry_id,action,before_revision,after_revision,reason,outcome,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)''', (
        operation['preview_id'] if operation else None, actor, principal_id,
        entry_id if entry_id is not None else (operation['target_id'] if operation else None), action,
        operation['target_revision'] if operation else None, after, reason, outcome, utcnow(),
    ))
    db.execute('DELETE FROM studio_audit WHERE id <= (SELECT MAX(id) FROM studio_audit) - ?', (MAX_AUDIT,))


def _status(operation):
    if operation['status'] in ('pending', 'approved') and _expired(operation['expires_at']):
        return 'expired'
    return operation['status']


def _preview(operation, *, detail=True):
    plan = json.loads(operation['plan_json'])
    result = {key: operation[key] for key in (
        'preview_id', 'principal_id', 'request_id', 'action', 'target_id', 'target_revision',
        'payload_hash', 'created_at', 'expires_at',
    )}
    result.update({key: plan[key] for key in ('reason', 'target_name', 'target_kind')})
    result.update(status=_status(operation), approval_required=True, warnings=[])
    if detail:
        result['diff'] = plan.get('diff')
    if operation['result_json']:
        result['result'] = json.loads(operation['result_json'])
    return result


def _operation(db, preview_id, principal_id=None):
    sql = 'SELECT * FROM studio_operations WHERE preview_id=?'
    args = (preview_id,)
    if principal_id is not None:
        sql += ' AND principal_id=?'
        args += (principal_id,)
    row = db.execute(sql, args).fetchone()
    if row is None:
        _error(404, 'Studio preview unavailable')
    return row


def _check_plan(db, grants, operation, plan, *, revisions=True):
    for file_id, scopes in plan['claims'].items():
        _access(grants, file_id, set(scopes))
    if revisions:
        guards = {**plan['dependencies'], operation['target_id']: operation['target_revision']}
        for file_id, revision in guards.items():
            if studio.get_entry(db, file_id)['revision'] != revision:
                _error(409, 'Studio revision changed; prepare a new operation')


def _prepare(db, principal_id, req):
    try:
        serialized = _json(req.model_dump())
        if len(json.dumps(req.model_dump(), ensure_ascii=False, allow_nan=False).encode()) > 1_000_000:
            _error(413, 'Studio operation exceeds the request budget')
    except (RecursionError, TypeError, ValueError):
        _error(422, 'Invalid operation JSON')
    request_hash = _digest(serialized)
    old = db.execute('SELECT * FROM studio_operations WHERE principal_id=? AND request_id=?',
                     (principal_id, req.request_id)).fetchone()
    grants = _grants(db, principal_id)
    if old:
        if old['request_hash'] != request_hash:
            _error(409, 'request_id was used with a different operation')
        status = _status(old)
        if status == 'expired':
            _error(410, 'Studio preview expired; use a new request_id')
        if status not in ('pending', 'approved', 'applied'):
            _error(409, 'Studio preview is closed; use a new request_id')
        _check_plan(db, grants, old, json.loads(old['plan_json']), revisions=status != 'applied')
        return _preview(old, detail=status != 'applied')
    for expired in db.execute(
        "SELECT preview_id,plan_json FROM studio_operations WHERE expires_at<=? AND length(plan_json)>300",
        (_now().isoformat(),),
    ).fetchall():
        previous = json.loads(expired['plan_json'])
        compact = {key: previous[key] for key in ('reason', 'target_name', 'target_kind', 'claims') if key in previous}
        if len(_json(compact)) < len(expired['plan_json']):
            db.execute('UPDATE studio_operations SET plan_json=? WHERE preview_id=?', (_json(compact), expired['preview_id']))
    target_id, plan = _plan(db, grants, req)
    plan_json = _json(plan)
    total, owned, volume, owned_volume = db.execute("""
        SELECT COUNT(*), COUNT(CASE WHEN principal_id=? THEN 1 END),
        COALESCE(SUM(length(CAST(plan_json AS BLOB))),0),
        COALESCE(SUM(CASE WHEN principal_id=? THEN length(CAST(plan_json AS BLOB)) ELSE 0 END),0)
        FROM studio_operations
    """, (principal_id, principal_id)).fetchone()
    size = len(plan_json.encode())
    if (total >= MAX_RECEIPTS or owned >= MAX_PRINCIPAL_RECEIPTS or
            volume + size > PREVIEW_BYTES or owned_volume + size > PRINCIPAL_PREVIEW_BYTES):
        _error(429, 'Studio preview or receipt budget exhausted')
    preview_id = str(uuid4())
    expires_at = _expiry(PREVIEW_TTL)
    payload_hash = _digest(_json([preview_id, principal_id, request_hash, target_id,
                                  req.expected_revision, expires_at, plan]))
    db.execute('''INSERT INTO studio_operations
        (preview_id,principal_id,request_id,request_hash,payload_hash,action,target_id,target_revision,
         plan_json,status,created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?,'pending',?,?)''', (
        preview_id, principal_id, req.request_id, request_hash, payload_hash, req.action, target_id,
        req.expected_revision, plan_json, utcnow(), expires_at,
    ))
    row = _operation(db, preview_id)
    _audit(db, f'agent:{principal_id}', principal_id, req.action, 'prepared', 'preview_created', operation=row)
    return _preview(row)


def _apply(db, principal_id, req):
    operation = _operation(db, req.preview_id, principal_id)
    if operation['request_id'] != req.request_id:
        _error(409, 'request_id does not match this preview')
    grants = _grants(db, principal_id)
    plan = json.loads(operation['plan_json'])
    status = _status(operation)
    if status == 'applied':
        _check_plan(db, grants, operation, plan, revisions=False)
        return {**json.loads(operation['result_json']), 'replayed': True}, None
    if status == 'expired':
        _error(410, 'Studio preview expired')
    if status == 'conflict':
        _error(409, 'Studio revision changed; prepare a new operation')
    if status != 'approved' or not operation['approved_by']:
        _error(403, 'A current human approval is required')

    actor = f'agent:{principal_id}'
    db.execute('SAVEPOINT studio_agent_apply')
    try:
        _check_plan(db, grants, operation, plan)
        if operation['action'] == 'create':
            entry = studio.create_entry(db, plan['mutation'], actor=actor)
        else:
            entry = studio.update_entry(db, operation['target_id'], plan['mutation'], actor=actor)
    except HTTPException as exc:
        db.execute('ROLLBACK TO studio_agent_apply')
        db.execute('RELEASE studio_agent_apply')
        outcome = 'conflict' if exc.status_code in (404, 409) else 'failed'
        db.execute('UPDATE studio_operations SET status=? WHERE preview_id=?', (outcome, req.preview_id))
        _audit(db, actor, principal_id, operation['action'], outcome, 'apply_precondition_failed', operation=operation)
        return None, exc
    db.execute('RELEASE studio_agent_apply')
    result = {'operation_id': req.preview_id, 'file_id': entry['id'], 'new_revision': entry['revision'],
              'replayed': False}
    db.execute("UPDATE studio_operations SET status='applied',result_json=? WHERE preview_id=?",
               (_json(result), req.preview_id))
    _audit(db, actor, principal_id, operation['action'], 'applied', 'human_review_verified',
           operation=operation, entry_id=entry['id'], after=entry['revision'])
    return result, None


def _principal(db, principal_id):
    row = db.execute('SELECT id,name,enabled,created_at FROM studio_agent_principals WHERE id=?',
                     (principal_id,)).fetchone()
    if row is None:
        _error(404, 'Studio principal unavailable')
    return {**dict(row), 'enabled': bool(row['enabled'])}


def _invalidate(db, principal_id, reason, *, file_id=None, removed=()):
    rows = db.execute("SELECT * FROM studio_operations WHERE principal_id=? AND status IN ('pending','approved')",
                      (principal_id,)).fetchall()
    for operation in rows:
        if file_id is not None:
            claims = json.loads(operation['plan_json'])['claims']
            if not set(removed).intersection(claims.get(file_id, ())):
                continue
        db.execute("UPDATE studio_operations SET status='revoked' WHERE preview_id=?", (operation['preview_id'],))
        _audit(db, 'human', principal_id, operation['action'], 'revoked', reason, operation=operation)


def _decision(db, preview_id, payload_hash, approve):
    operation = _operation(db, preview_id)
    if not hmac.compare_digest(payload_hash, operation['payload_hash']):
        _error(409, 'The displayed payload does not match this preview')
    status = _status(operation)
    next_status = 'approved' if approve else 'rejected'
    if not approve and status == 'rejected':
        return _preview(operation)
    if status == 'expired':
        _error(410, 'Studio preview expired')
    if status not in ('pending', 'approved'):
        _error(409, 'Studio preview is already closed')
    principal_id = operation['principal_id']
    if approve:
        if not _enabled() or not _principal(db, principal_id)['enabled']:
            _error(403, 'Studio principal is disabled')
        _check_plan(db, _grants(db, principal_id), operation, json.loads(operation['plan_json']))
        if status == 'approved':
            return _preview(operation)
    db.execute('UPDATE studio_operations SET status=?,approved_by=? WHERE preview_id=?',
               (next_status, 'human' if approve else None, preview_id))
    _audit(db, 'human', principal_id, operation['action'], next_status, 'human_review', operation=operation)
    return _preview(_operation(db, preview_id))


def _snapshot(db, grants, entry, revision, scopes, *, hidden=False):
    snapshot = studio.version_content(db, entry['id'], revision)
    _dependencies(db, grants, {**entry, **snapshot}, scopes, hidden=hidden)
    return snapshot


def _export_inputs(db, principal_id, file_id, revision, fmt):
    grants = _grants(db, principal_id)
    scopes = {'read', 'export'}
    _access(grants, file_id, scopes)
    entry = studio.get_entry(db, file_id)
    if entry['kind'] == 'folder':
        _error(422, 'Only individual files can be exported')
    if entry['revision'] != revision:
        entry = {**entry, **studio.version_content(db, entry['id'], revision)}
    dependencies = _dependencies(db, grants, entry, scopes)
    if fmt in ('svg', 'png') and entry['kind'] not in GRAPHIC_KINDS:
        _error(422, 'This Studio format requires a graphic document')
    source = entry['content'].get('source') if entry['kind'] == 'chart' and fmt in ('svg', 'png') else None
    related = [studio.get_entry(db, source['file_id'])] if source else []
    return entry, related, dependencies


def _build_artifact(entry, related, fmt):
    from app.studio_formats import export_entry

    data, media, extension = render(entry, related, fmt) if fmt in ('svg', 'png') else export_entry(entry, fmt)
    if len(data) > MAX_ARTIFACT:
        _error(413, 'Studio export exceeds the download budget')
    name = entry['name']
    return data, media, name if name.casefold().endswith('.' + extension) else f'{name}.{extension}'


def _export_receipt(export_id, expires_at, name, media, revision):
    return {'export_id': export_id, 'download_url': f'{AGENT_PREFIX}/exports/{export_id}', 'expires_at': expires_at,
            'owner_download_path': f'{HUMAN_PREFIX}/exports/{export_id}/download',
            'file_name': name, 'content_type': media, 'revision': revision}


def _reusable_export(db, principal_id, req, dependencies):
    ticket = db.execute('''SELECT e.id,e.expires_at,a.name,a.content_type,e.revision
        FROM studio_agent_exports e JOIN studio_agent_artifacts a ON a.export_id=e.id
        WHERE e.principal_id=? AND e.entry_id=? AND e.revision=? AND e.format=? AND e.expires_at>?
          AND a.dependencies_json=? ORDER BY e.expires_at DESC LIMIT 1''',
        (principal_id, req.file_id, req.revision, req.format, _now().isoformat(), _json(dependencies))).fetchone()
    return _export_receipt(*ticket) if ticket else None


def _artifact_response(db, ticket, actor):
    if ticket is None:
        _error(404, 'Studio export unavailable')
    if _expired(ticket['expires_at']):
        _error(410, 'Studio export expired')
    principal = ticket['principal_id']
    if not _principal(db, principal)['enabled']:
        _error(403, 'Studio principal is disabled')
    _export_inputs(db, principal, ticket['entry_id'], ticket['revision'], ticket['format'])
    artifact = db.execute('SELECT name,content_type,data,dependencies_json FROM studio_agent_artifacts WHERE export_id=?', (ticket['id'],)).fetchone()
    if artifact is None:
        _error(404, 'Studio export unavailable; prepare a new export')
    grants = _grants(db, principal)
    manifest = json.loads(artifact['dependencies_json'])
    for file_id in manifest:
        _access(grants, file_id, {'read', 'export'})
    for file_id, revision in manifest.items():
        if studio.get_entry(db, file_id)['revision'] != revision:
            _error(409, 'An exported Studio dependency changed; prepare a new export')
    _audit(db, actor, principal, 'export', 'downloaded', 'export_grants_verified', entry_id=ticket['entry_id'])
    return Response(artifact['data'], media_type=artifact['content_type'], headers={
        'Content-Disposition': f"attachment; filename*=UTF-8''{quote(artifact['name'], safe='')}",
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; sandbox",
    })


def attach_studio_agent(app, require_user):
    """Mount the bearer API and the root app's authenticated review API."""
    agent = APIRouter(prefix=AGENT_PREFIX, dependencies=[Depends(_require_enabled)])
    human = APIRouter(prefix=HUMAN_PREFIX, dependencies=[Depends(require_user)])

    @agent.get('/identity')
    def identity(request: Request):
        with _transaction() as db:
            return {'id': _authenticate(db, request)}

    @agent.get('/entries')
    def entries(request: Request, folder_id: FileId | None = None, cursor: FileId | None = None, limit: Limit = 50):
        with _transaction() as db:
            grants = _grants(db, _authenticate(db, request))
            return _entries(db, grants, folder_id=folder_id, cursor=cursor, limit=limit)

    @agent.get('/search')
    def search(request: Request, query: Annotated[str, Query(min_length=1, max_length=200)],
               folder_id: FileId | None = None, cursor: FileId | None = None, limit: Limit = 50):
        with _transaction() as db:
            grants = _grants(db, _authenticate(db, request))
            if not query.strip():
                _error(422, 'A search query is required')
            return _entries(db, grants, folder_id=folder_id, cursor=cursor, limit=limit, query=query.strip().casefold())

    @agent.get('/entries/{file_id}')
    def read(request: Request, file_id: FileId):
        with _transaction() as db:
            grants = _grants(db, _authenticate(db, request))
            _access(grants, file_id, {'read'}, hidden=True)
            entry = studio.get_entry(db, file_id)
            _dependencies(db, grants, entry, {'read'}, hidden=True)
            return _visible(entry, grants, body=True)

    @agent.get('/entries/{file_id}/versions')
    def versions(request: Request, file_id: FileId, cursor: Revision | None = None, limit: Limit = 20):
        with _transaction() as db:
            grants = _grants(db, _authenticate(db, request))
            _access(grants, file_id, {'read'}, hidden=True)
            entry = studio.get_entry(db, file_id)
            rows = db.execute('''SELECT revision, created_at FROM studio_versions
                WHERE entry_id=? AND (? IS NULL OR revision<?) ORDER BY revision DESC''', (file_id, cursor, cursor))
            items = []
            for row in rows:
                try:
                    _snapshot(db, grants, entry, row['revision'], {'read'}, hidden=True)
                except HTTPException as exc:
                    if exc.status_code == 404:
                        continue
                    raise
                items.append(dict(row))
                if len(items) > limit:
                    break
            return _items(items, limit, 'revision')

    @agent.get('/entries/{file_id}/versions/{revision}')
    def read_version(request: Request, file_id: FileId, revision: Revision):
        with _transaction() as db:
            grants = _grants(db, _authenticate(db, request))
            _access(grants, file_id, {'read'}, hidden=True)
            entry = studio.get_entry(db, file_id)
            return {'file_id': file_id, 'revision': revision, **_snapshot(db, grants, entry, revision, {'read'}, hidden=True)}

    @agent.post('/operations/prepare')
    def prepare(request: Request, req: Prepare):
        with _transaction(write=True) as db:
            return _prepare(db, _authenticate(db, request), req)

    @agent.post('/operations/prepare-restore')
    def prepare_restore(request: Request, req: PrepareRestore):
        with _transaction(write=True) as db:
            principal_id = _authenticate(db, request)
            fields = req.model_dump(exclude={'version_id'})
            return _prepare(db, principal_id, _parse(Prepare, {
                **fields, 'action': 'restore', 'payload': {'version_id': req.version_id},
            }))

    @agent.post('/operations/apply')
    def apply(request: Request, req: Apply):
        with _transaction(write=True) as db:
            result, error = _apply(db, _authenticate(db, request), req)
        if error:
            raise error
        return result

    @agent.post('/exports', status_code=201)
    def export(request: Request, req: Export):
        with _transaction() as db:
            principal = _authenticate(db, request)
            entry, related, dependencies = _export_inputs(db, principal, req.file_id, req.revision, req.format)
            previous = _reusable_export(db, principal, req, dependencies)
            if previous:
                return previous
        data, media, name = _build_artifact(entry, related, req.format)
        with _transaction(write=True) as db:
            principal_id = _authenticate(db, request)
            if principal_id != principal or _export_inputs(db, principal_id, req.file_id, req.revision, req.format) != (entry, related, dependencies):
                _error(409, 'Studio export inputs changed; prepare another export')
            previous = _reusable_export(db, principal, req, dependencies)
            if previous:
                return previous
            export_id, expires_at = str(uuid4()), _expiry(EXPORT_TTL)
            db.execute('DELETE FROM studio_agent_exports WHERE expires_at<=?', (_now().isoformat(),))
            count, total = db.execute('SELECT COUNT(CASE WHEN principal_id=? THEN 1 END), COUNT(*) FROM studio_agent_exports',
                                      (principal_id,)).fetchone()
            if count >= 50 or total >= 500:
                _error(429, 'Too many active Studio exports')
            own_bytes, all_bytes = db.execute('''SELECT COALESCE(SUM(CASE WHEN e.principal_id=? THEN length(a.data) ELSE 0 END),0),
                COALESCE(SUM(length(a.data)),0) FROM studio_agent_artifacts a JOIN studio_agent_exports e ON e.id=a.export_id''',
                                             (principal_id,)).fetchone()
            if own_bytes + len(data) > PRINCIPAL_EXPORT_BYTES or all_bytes + len(data) > GLOBAL_EXPORT_BYTES:
                _error(429, 'Studio active exports exceed the byte budget')
            db.execute('INSERT INTO studio_agent_exports VALUES (?,?,?,?,?,?)', (
                export_id, principal_id, req.file_id, req.revision, req.format, expires_at,
            ))
            db.execute('INSERT INTO studio_agent_artifacts VALUES (?,?,?,?,?)', (export_id, name, media, data, _json(dependencies)))
            _audit(db, f'agent:{principal_id}', principal_id, 'export', 'prepared', 'export_ticket_created',
                   entry_id=req.file_id)
            return _export_receipt(export_id, expires_at, name, media, req.revision)

    @agent.get('/exports/{export_id}')
    def download(request: Request, export_id: FileId):
        with _transaction(write=True) as db:
            principal_id = _authenticate(db, request)
            ticket = db.execute('SELECT * FROM studio_agent_exports WHERE id=? AND principal_id=?',
                                (export_id, principal_id)).fetchone()
            return _artifact_response(db, ticket, f'agent:{principal_id}')

    @human.get('/exports/{export_id}/download', dependencies=[Depends(_require_enabled)])
    def owner_download(export_id: FileId):
        with _transaction(write=True) as db:
            ticket = db.execute('SELECT * FROM studio_agent_exports WHERE id=?', (export_id,)).fetchone()
            return _artifact_response(db, ticket, 'human')

    @human.get('/principals')
    def principals():
        with _transaction() as db:
            rows = db.execute('SELECT id,name,enabled,created_at FROM studio_agent_principals ORDER BY created_at,id')
            return {'enabled': _enabled(), 'items': [{**dict(row), 'enabled': bool(row['enabled'])} for row in rows]}

    @human.post('/principals', status_code=201)
    def create_principal(req: PrincipalCreate):
        name = req.name.strip()
        if not name or any(ord(ch) < 32 for ch in name):
            _error(422, 'Invalid principal name')
        with _transaction(write=True) as db:
            principal_id = str(uuid4())
            token = TOKEN_PREFIX + secrets.token_urlsafe(32)
            db.execute('INSERT INTO studio_agent_principals (id,name,token_hash,created_at) VALUES (?,?,?,?)',
                       (principal_id, name, _digest(token), utcnow()))
            _audit(db, 'human', principal_id, 'principal', 'created', 'principal_created')
            return JSONResponse({'principal': _principal(db, principal_id), 'token': token}, status_code=201,
                                headers={'Cache-Control': 'no-store'})

    @human.patch('/principals/{principal_id}')
    def principal_status(principal_id: FileId, req: PrincipalStatus):
        with _transaction(write=True) as db:
            principal = _principal(db, principal_id)
            if principal['enabled'] != req.enabled:
                db.execute('UPDATE studio_agent_principals SET enabled=? WHERE id=?', (req.enabled, principal_id))
                if not req.enabled:
                    _invalidate(db, principal_id, 'principal_disabled')
                _audit(db, 'human', principal_id, 'principal', 'enabled' if req.enabled else 'disabled',
                       'principal_status_changed')
            return _principal(db, principal_id)

    @human.get('/principals/{principal_id}/grants')
    def grants(principal_id: FileId):
        with _transaction() as db:
            _principal(db, principal_id)
            return {'items': [{'file_id': file_id, 'scopes': sorted(scopes)}
                              for file_id, scopes in sorted(_grants(db, principal_id).items())]}

    @human.put('/principals/{principal_id}/grants/{file_id}')
    def update_grant(principal_id: FileId, file_id: FileId, req: Grant):
        scopes = set(req.scopes)
        if len(scopes) != len(req.scopes):
            _error(422, 'Duplicate grant scopes')
        with _transaction(write=True) as db:
            _principal(db, principal_id)
            if scopes:
                entry = studio.get_entry(db, file_id)
                allowed = {'read', 'create_child'} if entry['kind'] == 'folder' else {'read', 'write', 'export'}
                if not scopes <= allowed:
                    _error(422, 'The requested scope does not apply to this entry kind')
            old = _grants(db, principal_id).get(file_id, set())
            if scopes != old:
                db.execute('DELETE FROM studio_grants WHERE principal_id=? AND entry_id=?', (principal_id, file_id))
                db.executemany('INSERT INTO studio_grants VALUES (?,?,?)',
                               [(principal_id, file_id, scope) for scope in sorted(scopes)])
                if removed := old - scopes:
                    _invalidate(db, principal_id, 'grant_revoked', file_id=file_id, removed=removed)
                _audit(db, 'human', principal_id, 'grant', 'changed', 'file_scopes_changed', entry_id=file_id)
            return {'file_id': file_id, 'scopes': sorted(scopes)}

    @human.get('/operations')
    def operations(status: Literal['pending', 'approved', 'applied', 'rejected', 'revoked', 'expired', 'conflict', 'failed'] | None = None,
                   cursor: Revision | None = None, limit: Limit = 50):
        with _transaction() as db:
            rows = db.execute('SELECT rowid AS page_id,* FROM studio_operations WHERE (? IS NULL OR rowid<?) ORDER BY rowid DESC',
                              (cursor, cursor))
            items, page_ids = [], []
            for row in rows:
                if status is not None and _status(row) != status:
                    continue
                items.append(_preview(row, detail=False))
                page_ids.append(row['page_id'])
                if len(items) > limit:
                    break
            return {'items': items[:limit], 'next_cursor': page_ids[limit - 1] if len(items) > limit else None}

    @human.get('/operations/{preview_id}')
    def operation(preview_id: FileId):
        with _transaction() as db:
            return _preview(_operation(db, preview_id))

    @human.post('/operations/{preview_id}/approve')
    def approve(preview_id: FileId, req: Decision):
        with _transaction(write=True) as db:
            return _decision(db, preview_id, req.payload_hash, True)

    @human.post('/operations/{preview_id}/reject')
    def reject(preview_id: FileId, req: Decision):
        with _transaction(write=True) as db:
            return _decision(db, preview_id, req.payload_hash, False)

    @human.get('/audit')
    def audit(cursor: Revision | None = None, limit: Limit = 50, principal_id: FileId | None = None):
        with _transaction() as db:
            rows = db.execute('''SELECT * FROM studio_audit WHERE (? IS NULL OR id<?)
                AND (? IS NULL OR principal_id=?) ORDER BY id DESC LIMIT ?''',
                              (cursor, cursor, principal_id, principal_id, limit + 1))
            return _items([dict(row) for row in rows], limit, 'id')

    app.include_router(agent)
    app.include_router(human)
