"""Owner-only management plus opt-in OAuth collaboration API."""
import json
import sqlite3
import os
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app import ai_collaboration as policy, collaboration_records as records
from app.collaboration_identity import (available_families, enabled, family_active,
                                        require_enabled, require_oauth_write, verified_grant)
from app.storage import connection, utcnow
from app.engagement import local_zone, write_activity
from app.collaboration_activity import summarize_activity, own_audit
from app.studio_agent import _build_artifact
from app.studio_routes import attachment
from app import collaboration_projects as project_ops, collaboration_studio as studio_ops
from app import collaboration_project_crud as project_crud, collaboration_migration as migration
from app import collaboration_access as access
from app import collaboration_audit


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class NewMember(Strict):
    name: str = Field(min_length=1, max_length=100)


class MemberProfile(Strict):
    name: str = Field(min_length=1,max_length=100)
    avatar: str = Field(min_length=1,max_length=12)
    accent: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")


class Rule(Strict):
    capability: str
    scope: str = Field(min_length=1, max_length=200)
    mode: Literal["deny", "approval", "direct"]


class Policy(Strict):
    revision: int = Field(ge=0)
    enabled: bool
    daily_enabled: bool
    rules: list[Rule] = Field(max_length=2000)


class Binding(Strict):
    member_id: str = Field(min_length=1, max_length=100)
    family: str = Field(min_length=1, max_length=100)


class JournalImport(Strict):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class TaskCompletion(Strict):
    expected_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    completed: bool


class Review(Strict):
    approve: bool
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


def initialize(db):
    policy.initialize(db)
    records.initialize(db)
    project_ops.initialize(db)
    if 'before_json' not in {col[1] for col in db.execute('PRAGMA table_info(ai_collab_requests)')}:
        db.execute("ALTER TABLE ai_collab_requests ADD COLUMN before_json TEXT NOT NULL DEFAULT 'null'")
    records.prune_requests(db)


def actor(db, grant):
    member = policy.resolve_member(db, *grant)
    if member is None:
        raise HTTPException(403, "Grant is not bound to an enabled member")
    return member


def member_revision(db, member):
    return db.execute("SELECT revision FROM ai_collab_members WHERE id=?", (member,)).fetchone()[0]


def authorize_change(db, grant, member, change):
    # Resolve stored identity and resource before authorizing the exact operation.
    if isinstance(change, project_ops.ProjectChange):
        cap, resource, existing = project_ops.plan(db, change, grant)
        resources = (resource,)
    elif isinstance(change, project_crud.CRUDChange):
        cap, resources, existing = project_crud.plan(db, change, grant)
    elif isinstance(change, studio_ops.StudioChange):
        cap, resources, existing = studio_ops.plan(db, grant, change)
    else:
        resource, existing = records.plan(db, change, member, grant)
        cap = records.capability(change)
        resources = (resource,)
    mode = policy.decision(db, *grant, cap, resources)
    if isinstance(change, (studio_ops.StudioChange, project_crud.CRUDChange)):
        for extra_cap, extra_targets in existing[2 if isinstance(change, studio_ops.StudioChange) else 3]:
            child_mode = policy.decision(db, *grant, extra_cap, extra_targets)
            if child_mode == "deny":
                mode = "deny"
                break
            if child_mode == "approval" and mode != "deny":
                mode = "approval"
    if mode == "deny":
        raise HTTPException(403, "Operation not granted")
    return cap, mode, existing


def apply_record(db, change, member, existing):
    try:
        if isinstance(change, project_ops.ProjectChange):
            return project_ops.apply(db, change, member, existing)
        if isinstance(change, project_crud.CRUDChange):
            return project_crud.apply(db, change, member, existing)
        if isinstance(change, studio_ops.StudioChange):
            return studio_ops.apply(db, change, member, existing)
        return records.apply(db, change, member, existing)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Record already exists or conflicts") from None


def before_snapshot(db, change, existing):
    if isinstance(change, project_crud.CRUDChange):
        return {"target":existing[1],"affected_dependents":existing[4]}
    if isinstance(change, studio_ops.StudioChange):
        return {"target":existing[1],"affected_descendants":existing[3]}
    if isinstance(change, project_ops.ProjectChange):
        if change.target_id is None:
            return None
        table = "tasks" if change.action == "change_task_status" else "projects"
        row = db.execute(f"SELECT * FROM {table} WHERE id=?", (change.target_id,)).fetchone()
        return dict(row) if row else None
    return records.view(existing) if existing is not None else None


def submit_change(db, grant, change):
    member = actor(db, grant)
    records.prune_requests(db)
    proposal = change.model_dump(mode="json")
    fingerprint = records.digest(proposal)
    previous = db.execute("SELECT * FROM ai_collab_requests WHERE member_id=? AND request_id=?",
                          (member, change.request_id)).fetchone()
    if previous:
        if (previous["fingerprint"] != fingerprint or
                (previous["issuer"], previous["family"]) != grant):
            raise HTTPException(409, "Request ID already used")
        if previous["policy_revision"] != member_revision(db, member):
            raise HTTPException(409, "Policy changed; reread and use a new request ID")
        # Receipt only; never replay record contents. A new policy revision
        # or revoked grant cannot retrieve past results through this path.
        return {"request": previous["id"], "state": previous["state"],
                "result": json.loads(previous["result"]) if previous["result"] else None}
    cap, mode, existing = authorize_change(db, grant, member, change)
    before = before_snapshot(db, change, existing) if mode == "approval" else None
    request = str(uuid4())
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(timespec="seconds")
    if mode == "approval":
        records.pending_budget(db,member,proposal,before)
        result, state = None, "pending"
        records.audit(db, member, cap, request, "pending")
    else:
        result, state = apply_record(db, change, member, existing), "applied"
    db.execute("""INSERT INTO ai_collab_requests
        (id,member_id,issuer,family,request_id,fingerprint,proposal,capability,policy_revision,state,expires_at,result,before_json)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (request, member, *grant, change.request_id,
            fingerprint, records.canonical(proposal) if state=="pending" else "null", cap, member_revision(db, member), state,
            expiry, records.canonical(result) if result is not None else None, records.canonical(before)))
    return {"request": request, "state": state, "result": result}


def review_change(db, request_id, review):
    op = db.execute("SELECT * FROM ai_collab_requests WHERE id=?", (request_id,)).fetchone()
    if not op:
        raise HTTPException(404, "Request unavailable")
    revocable=op["state"]=="approved" and op["capability"].startswith("access.") and not review.approve
    if op["fingerprint"] != review.fingerprint or (op["state"] != "pending" and not revocable):
        raise HTTPException(409, "Request changed or already decided")
    if not review.approve:
        db.execute("UPDATE ai_collab_requests SET state='rejected',proposal='null',before_json='null' WHERE id=?", (request_id,))
        records.audit(db, "human", op["capability"], request_id, "rejected")
        return {"state": "rejected"}
    if not enabled():
        raise HTTPException(403, "Collaboration MCP is disabled")
    if op["expires_at"] <= utcnow():
        raise HTTPException(410, "Request expired")
    if op["capability"].startswith("access."):
        return access.approve(db,op)
    require_oauth_write()
    grant = (op["issuer"], op["family"])
    if not family_active(*grant, write=True) or actor(db, grant) != op["member_id"]:
        raise HTTPException(403, "Grant revoked")
    member = op["member_id"]
    if member_revision(db, member) != op["policy_revision"]:
        raise HTTPException(409, "Policy changed; request again")
    if op["capability"].startswith(("project.", "task.", "feature.", "milestone.", "activity.")):
        raw = json.loads(op["proposal"])
        model = project_ops.ProjectChange if raw["action"] in project_ops.ACTIONS else project_crud.CRUDChange
        change = model.model_validate(raw)
    elif op["capability"].startswith("studio."):
        change = studio_ops.StudioChange.model_validate_json(op["proposal"])
    else:
        change = records.Change.model_validate_json(op["proposal"])
    cap, mode, existing = authorize_change(db, grant, member, change)
    if cap != op["capability"] or mode != "approval":
        raise HTTPException(409, "Authorization changed")
    result = apply_record(db, change, member, existing)
    db.execute("UPDATE ai_collab_requests SET state='applied',result=?,proposal='null',before_json='null' WHERE id=?",
               (records.canonical(result), request_id))
    records.audit(db, "human", cap, request_id, "approved")
    return {"state": "applied", "result": result}



def attach(app, require_user):
    human = APIRouter(prefix="/api/collaboration", dependencies=[Depends(require_user)])
    agent = APIRouter(prefix="/api/collaboration-agent", dependencies=[Depends(require_enabled)])

    @human.get("/members")
    def members():
        with connection() as db:
            return {"items": [dict(x) for x in db.execute("""SELECT m.*,
                (SELECT MAX(a.created_at) FROM ai_collab_audit a WHERE a.actor=m.id AND a.outcome='applied') last_activity
                FROM ai_collab_members m ORDER BY name,id""")],
                    "capabilities": sorted(policy.CAPABILITIES), "mcp_enabled": enabled(),
                    "timezone":str(local_zone()),"workspace_day":datetime.now(local_zone()).date().isoformat(),
                    "mcp_url":os.getenv("DAYLIGHT_MCP_OAUTH_ORIGIN","").rstrip("/")+"/mcp"
                              if os.getenv("DAYLIGHT_MCP_OAUTH_ORIGIN","").startswith("https://") else None}

    @human.post("/members", status_code=201)
    def new_member(req: NewMember):
        with connection() as db:
            try:
                member = policy.create_member(db, req.name)
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            records.audit(db, "human", "member.create", member, "applied")
            return {"id": member}

    @human.put("/members/{member_id}/profile")
    def update_profile(member_id: str, req: MemberProfile):
        name,avatar=req.name.strip(),req.avatar.strip()
        if not name or not avatar or any(ord(ch)<32 for ch in name+avatar):
            raise HTTPException(422,"Invalid member profile")
        with connection() as db:
            if not db.execute("UPDATE ai_collab_members SET name=?,avatar=?,accent=? WHERE id=?",
                    (name,avatar,req.accent,member_id)).rowcount:
                raise HTTPException(404,"Member unavailable")
            records.audit(db,"human","member.profile",member_id,"applied")
            return {"state":"applied"}

    @human.get("/scopes")
    def scopes():
        items=[{"key":"*","label":"全部资源"},{"key":"self","label":"成员自己的空间"},
               {"key":"owner:human","label":"用户的日常空间"},{"key":"project:workspace","label":"项目创建空间"},
               {"key":"project:unassigned","label":"未分配项目的任务"},{"key":"studio:root","label":"Studio 根目录"}]
        with connection() as db:
            for table,kind,title in (("projects","project","name"),("tasks","task","title"),
                                     ("milestones","milestone","title"),("features","feature","title")):
                for row in db.execute(f"SELECT id,{title} label FROM {table} ORDER BY id DESC LIMIT 500"):
                    items.append({"key":kind+":"+str(row["id"]),"label":row["label"]})
            for row in db.execute("SELECT id,name,kind,parent_id,deleted_at FROM studio_entries ORDER BY updated_at DESC LIMIT 1000"):
                items.append({"key":("dir:" if row["kind"]=="folder" else "file:")+row["id"],"label":row["name"]+("（回收站）" if row["deleted_at"] else ""),"parent_key":"dir:"+row["parent_id"] if row["parent_id"] else "studio:root","deleted":bool(row["deleted_at"])})
            for row in db.execute("SELECT id,name FROM ai_collab_members ORDER BY name,id"):
                items.append({"key":"owner:"+row["id"],"label":row["name"]+" 的日常"})
            for row in db.execute("SELECT id,kind,owner,day FROM ai_collab_records WHERE deleted=0 ORDER BY day DESC LIMIT 500"):
                items.append({"key":"record:"+row["id"],"label":row["day"]+" · "+row["kind"]+" · "+row["owner"]})
        items.extend({"key":"kind:"+kind,"label":kind} for kind in sorted(records.KINDS))
        return {"items":items}

    @human.get("/members/{member_id}/policy")
    def get_policy(member_id: str):
        with connection() as db:
            row = db.execute("SELECT * FROM ai_collab_members WHERE id=?", (member_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Member unavailable")
            rules = [dict(x) for x in db.execute("""SELECT capability,scope,mode FROM ai_collab_rules
                WHERE member_id=? ORDER BY capability,scope""", (member_id,))]
            return {"member": dict(row), "rules": rules}

    @human.put("/members/{member_id}/policy")
    def save_policy(member_id: str, req: Policy):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                revision = policy.replace_policy(db, member_id, req.revision, enabled=req.enabled,
                    daily_enabled=req.daily_enabled, rules=[(r.capability,r.scope,r.mode) for r in req.rules])
            except ValueError as e:
                raise HTTPException(409, str(e)) from None
            records.audit(db, "human", "policy.replace", member_id, "applied")
            return {"revision": revision}

    @human.get("/bindings")
    def bindings():
        issuer, families = available_families()
        with connection() as db:
            return {"issuer": issuer, "families": families, "bindings": [dict(x) for x in
                db.execute("SELECT * FROM ai_collab_bindings WHERE issuer=?", (issuer,))]}

    @human.post("/bindings")
    def bind(req: Binding):
        issuer, families = available_families()
        if req.family not in {x["family"] for x in families}:
            raise HTTPException(404, "Grant unavailable")
        with connection() as db:
            try:
                policy.bind_family(db, req.member_id, issuer, req.family)
            except (ValueError, sqlite3.IntegrityError):
                raise HTTPException(409, "Grant already bound or member unavailable") from None
            records.audit(db, "human", "binding.create", req.member_id, "applied")
            return {"state": "bound"}

    @human.post("/bindings/revoke")
    def revoke(req: Binding):
        with connection() as db:
            row = db.execute("""SELECT issuer FROM ai_collab_bindings WHERE family=? AND member_id=?""",
                             (req.family, req.member_id)).fetchone()
            if not row:
                raise HTTPException(404, "Binding unavailable")
            policy.revoke_family(db, row["issuer"], req.family)
            records.audit(db, "human", "binding.revoke", req.member_id, "applied")
            return {"state": "revoked"}

    @human.get("/legacy-journal/preview")
    def legacy_preview():
        with connection() as db:
            db.execute("BEGIN")
            return migration.preview(db)

    @human.post("/legacy-journal/import")
    def legacy_import(req: JournalImport):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return migration.import_journal(db,req.fingerprint)

    @human.get("/tasks")
    def board_tasks(day: str | None = None, month: str | None = None):
        try:
            if day is not None and date.fromisoformat(day).isoformat()!=day:
                raise ValueError
            if month is not None and date.fromisoformat(month+"-01").isoformat()!=month+"-01":
                raise ValueError
        except ValueError:
            raise HTTPException(422,"Invalid calendar date") from None
        with connection() as db:
            rows=db.execute("""SELECT * FROM tasks
                WHERE (? IS NULL OR plan_date=? OR due_date=?)
                  AND (? IS NULL OR substr(plan_date,1,7)=? OR substr(due_date,1,7)=?)
                ORDER BY CASE WHEN status='done' THEN 1 ELSE 0 END,
                COALESCE(plan_date,due_date,'9999-12-31'),id DESC LIMIT 500""",
                (day,day,day,month,month,month))
            return {"items":[dict(row)|{"mcp_version":project_ops.version(db,"tasks",dict(row))}
                             for row in rows],
                    "workspace_day":datetime.now(local_zone()).date().isoformat(),
                    "timezone":str(local_zone())}

    @human.post("/tasks/{identifier}/completion")
    def board_task_completion(identifier: int, req: TaskCompletion):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM tasks WHERE id=?",(identifier,)).fetchone()
            if row is None:
                raise HTTPException(404,"Task unavailable")
            if project_ops.version(db,"tasks",dict(row))!=req.expected_version:
                raise HTTPException(409,"Task changed; refresh first")
            status="done" if req.completed else "todo"
            if row["status"]!=status:
                now=utcnow()
                db.execute("UPDATE tasks SET status=?,completed_at=?,updated_at=? WHERE id=?",
                           (status,now if req.completed else None,now,identifier))
                write_activity(db,row["project_id"],"task",identifier,
                               "completed" if req.completed else "reopened" if row["status"]=="done" else "status_changed",
                               detail=f'{row["status"]} → {status}: {row["title"]}')
                records.audit(db,"human","task.complete" if req.completed else "task.reopen",str(identifier),"applied")
            return {"state":"applied"}

    @human.get("/records")
    def human_records(day: str | None = None, month: str | None = None):
        if month is not None:
            try:
                if date.fromisoformat(month+'-01').isoformat()!=month+'-01': raise ValueError
            except ValueError:
                raise HTTPException(422,'Invalid calendar month') from None
        with connection() as db:
            return {"items": [records.view(r) for r in db.execute("""SELECT * FROM ai_collab_records
                WHERE deleted=0 AND (? IS NULL OR day=?) AND (? IS NULL OR substr(day,1,7)=?)
                ORDER BY day DESC,created_at DESC LIMIT 500""", (day,day,month,month))]}

    @human.post("/records")
    def human_change(req: records.Change):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            # The owner can manage the board; human changes use their own
            # idempotency receipts rather than claiming to be an AI member.
            proposal = req.model_dump(mode="json")
            fingerprint = records.digest(proposal)
            old = db.execute("""SELECT fingerprint,result FROM ai_collab_requests
                WHERE member_id='human' AND request_id=?""", (req.request_id,)).fetchone()
            if old:
                if old["fingerprint"] != fingerprint:
                    raise HTTPException(409, "Request ID already used")
                return json.loads(old["result"])
            _, existing = records.plan(db, req, "human")
            result = apply_record(db, req, "human", existing)
            db.execute("""INSERT INTO ai_collab_requests(id,member_id,issuer,family,request_id,fingerprint,proposal,capability,policy_revision,state,expires_at,result) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (str(uuid4()), "human", "", "", req.request_id, fingerprint, "null",
                records.capability(req), 0, "applied", utcnow(), records.canonical(result)))
            return result

    @human.get("/requests")
    def requests():
        with connection() as db:
            def items(state):
                return [{k:x[k] for k in ("id","member_id","fingerprint","capability","state","expires_at")}
                        | {"proposal":json.loads(x["proposal"]),"before":json.loads(x["before_json"])}
                        for x in db.execute("SELECT * FROM ai_collab_requests WHERE state=? AND expires_at>? ORDER BY expires_at DESC LIMIT 200",
                                            (state,utcnow()))]
            return {"items":items("pending"),"approved":items("approved")}

    @human.post("/requests/{request_id}/review")
    def review(request_id: str, req: Review):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return review_change(db, request_id, req)

    collaboration_audit.attach(app, human, require_user)

    @agent.get("/identity")
    def identity(request: Request):
        grant = verified_grant(request)
        # Identity may be queried before binding, but no business data.
        with connection() as db:
            member = policy.resolve_member(db, *grant)
            return {"member_id": member, "bound": member is not None, "connection_hint": grant[1][:10]}

    @agent.post("/access")
    def request_disclosure(request: Request, req: access.AccessRequest):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return access.request_access(db,grant,req)

    @agent.get("/access/{ticket}")
    def redeem_disclosure(request: Request, ticket: str):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            _,result=access.checked(db,grant,ticket,"approved")
        disclosed=access.materialize(result)
        if verified_grant(request)!=grant:
            raise HTTPException(403,"Grant changed")
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            access.consume(db,grant,ticket,result[1])
        return disclosed

    @agent.get("/projects")
    def projects(request: Request):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db, grant)
            return project_ops.snapshot(db, grant)

    @agent.get("/project-activity")
    def project_activity(request: Request, project_id: int | None = None):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db,grant)
            if project_id is not None and policy.decision(db,*grant,"project.read",
                    (policy.Resource("project:"+str(project_id),"human"),))!="direct":
                raise HTTPException(404,"Project unavailable")
            return project_ops.activity(db,grant,project_id)

    @agent.get("/project-activity-summary")
    def project_activity_summary(request: Request, project_id: int | None = None):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db,grant)
            return project_ops.activity(db,grant,project_id,summary=True)

    @agent.get("/project-deletion-preview")
    def deletion_preview(request: Request, entity: Literal["project","milestone"], identifier: int):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db,grant)
            return project_crud.deletion_preview(db,grant,entity,identifier)

    @agent.post("/projects")
    def change_project(request: Request, req: project_ops.ProjectChange | project_crud.CRUDChange):
        grant = verified_grant(request, write=True)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return submit_change(db, grant, req)

    @agent.get("/studio")
    def studio_list(request: Request, query: str | None = None):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db, grant)
            return studio_ops.list_visible(db, grant, query[:200] if query is not None else None)

    @agent.get("/studio/{folder_id}/backup")
    def studio_backup(request: Request, folder_id: str):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            member=actor(db,grant)
            raw=studio_ops.backup_export(db,grant,folder_id)
            records.audit(db,member,"studio.backup.export",folder_id,"applied")
            return attachment(raw,"application/zip","daylight-scoped-backup.zip")

    @agent.get("/studio-trash")
    def studio_trash(request: Request):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db,grant)
            return studio_ops.trash_visible(db,grant)

    @agent.get("/studio/{entry_id}/attachments")
    def studio_attachments(request: Request, entry_id: str):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db,grant)
            return studio_ops.attachment_list(db,grant,entry_id)

    @agent.get("/studio/{entry_id}/attachments/{attachment_id}")
    def studio_attachment_download(request: Request, entry_id: str, attachment_id: str):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db,grant)
            raw,media,name=studio_ops.attachment_read(db,grant,entry_id,attachment_id)
            return attachment(raw,media,name)

    @agent.get("/studio/{entry_id}")
    def studio_read(request: Request, entry_id: str):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db, grant)
            return studio_ops.read(db, grant, entry_id)

    @agent.get("/studio/{entry_id}/versions")
    def studio_versions(request: Request, entry_id: str, revision: int | None = None):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            actor(db, grant)
            return studio_ops.versions(db, grant, entry_id) if revision is None else studio_ops.read_version(db, grant, entry_id, revision)

    @agent.get("/studio/{entry_id}/export")
    def studio_export(request: Request, entry_id: str, revision: int,
                      format: Literal["json","source","md","html","csv","xlsx","svg","png"]):
        grant=verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            member=actor(db,grant)
            entry,related,manifest=studio_ops.export_inputs(db,grant,entry_id,revision,format)
        artifact,media,name=_build_artifact(entry,related,format)
        if verified_grant(request)!=grant:
            raise HTTPException(403,"Grant changed")
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            actor(db,grant)
            _,_,current=studio_ops.export_inputs(db,grant,entry_id,revision,format)
            if current!=manifest:
                raise HTTPException(409,"Export source changed")
            records.audit(db,member,"studio.file.export",entry_id,"applied")
        return attachment(artifact,media,name)

    @agent.post("/studio")
    def studio_change(request: Request, req: studio_ops.StudioChange):
        grant = verified_grant(request, write=True)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return submit_change(db, grant, req)

    @agent.get("/records")
    def list_records(request: Request, kind: str, day: str | None = None):
        grant = verified_grant(request)
        if kind not in records.KINDS:
            raise HTTPException(422, "Unsupported record kind")
        with connection() as db:
            db.execute("BEGIN")
            member = actor(db, grant)
            items = []
            for row in db.execute("""SELECT * FROM ai_collab_records WHERE kind=? AND deleted=0
                AND (? IS NULL OR day=?) ORDER BY day DESC,created_at DESC""", (kind,day,day)):
                cap = records.read_capability(kind)
                caps = {cap, kind+".read"} if kind+".read" in policy.CAPABILITIES else {cap}
                if records.visible_shared(row, member) and all(
                        policy.decision(db, *grant, c, (records.resource(row),)) == "direct" for c in caps):
                    items.append(records.view(row))
                    if len(items) >= 200:
                        break
            return {"items": items}

    @agent.post("/records")
    def change(request: Request, req: records.Change):
        grant = verified_grant(request, write=True)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return submit_change(db, grant, req)

    @human.get("/work-summary")
    def human_summary(member_id: str, start: str, end: str):
        with connection() as db:
            if not records.member_exists(db,member_id):
                raise HTTPException(404,"Member unavailable")
            return summarize_activity(db,member_id,start,end)

    @agent.get("/heatmap")
    def heatmap(request: Request, start: str, end: str):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            member=actor(db,grant)
            resource=policy.Resource("owner:"+member,member)
            if policy.decision(db,*grant,"daily.heatmap.read",(resource,))!="direct":
                raise HTTPException(403,"Heatmap not granted")
            return summarize_activity(db,member,start,end)

    @agent.get("/report")
    def report(request: Request, start: str, end: str):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            member=actor(db,grant)
            resource=policy.Resource("owner:"+member,member)
            if policy.decision(db,*grant,"shared.report.read",(resource,))!="direct":
                raise HTTPException(403,"Report not granted")
            return summarize_activity(db,member,start,end)

    @agent.get("/work-summary")
    def summary(request: Request):
        grant = verified_grant(request)
        with connection() as db:
            db.execute("BEGIN")
            member = actor(db, grant)
            resource = policy.Resource("owner:"+member, member)
            if policy.decision(db, *grant, "audit.read_own", (resource,)) != "direct":
                raise HTTPException(403, "Audit not granted")
            return own_audit(db,member)

    app.include_router(human)
    app.include_router(agent)
