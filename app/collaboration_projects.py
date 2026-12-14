"""Member-aware project reads and the existing four validated mutations."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import ai_collaboration as policy
from app.agent_api import (snapshot_data, write_agent_change, AgentTask, AgentStatus,
                           AgentNextStep, AgentFeatureDraft)
from app.collaboration_records import digest, audit

ACTIONS = {
    "create_task": ("task.create", AgentTask),
    "change_task_status": ("task.update", AgentStatus),
    "update_next_step": ("project.update", AgentNextStep),
    "propose_feature": ("feature.create_draft", AgentFeatureDraft),
}


class ProjectChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["create_task","change_task_status","update_next_step","propose_feature"]
    target_id: int | None = Field(default=None, ge=1, le=2**63-1)
    expected_version: str = Field(min_length=1, max_length=64)
    payload: dict
    request_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{12,100}$")
    reason: str = Field(min_length=12, max_length=1200)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS ai_collab_project_revisions (
        kind TEXT NOT NULL, entity_id INTEGER NOT NULL, revision INTEGER NOT NULL,
        PRIMARY KEY(kind, entity_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS ai_collab_activity_origins (
        activity_id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS ai_collab_preserve_activity_origin
        BEFORE UPDATE OF project_id ON activities
        WHEN OLD.project_id IS NOT NULL AND NEW.project_id IS NULL
        BEGIN INSERT OR IGNORE INTO ai_collab_activity_origins VALUES(OLD.id,OLD.project_id); END""")
    for table in ("projects","tasks","milestones","features"):
        for event, row in (("INSERT","NEW"),("UPDATE","NEW"),("DELETE","OLD")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS ai_collab_{table}_{event.lower()}
                AFTER {event} ON {table} BEGIN
                INSERT INTO ai_collab_project_revisions VALUES('{table}',{row}.id,1)
                ON CONFLICT(kind,entity_id) DO UPDATE SET revision=revision+1; END""")


def version(db, table, item):
    revision = db.execute("SELECT revision FROM ai_collab_project_revisions WHERE kind=? AND entity_id=?",
                          (table,item["id"])).fetchone()
    return digest([revision[0] if revision else 0, dict(item)])


def resource(singular, item):
    parents = ("project:"+str(item["project_id"]),) if item.get("project_id") else ("project:unassigned",) if singular=="task" else ()
    return policy.Resource(singular+":"+str(item["id"]), "human", parents)


def snapshot(db, grant):
    data = snapshot_data(db)
    result = {"warning":data["warning"]}
    for group, singular in (("projects","project"),("tasks","task"),
                            ("milestones","milestone"),("features","feature")):
        result[group] = []
        for item in data[group]:
            target = resource(singular,item)
            if all(policy.decision(db,*grant,singular+"."+action,(target,))=="direct"
                   for action in ("list","read")):
                result[group].append(item | {"mcp_version":version(db,group,item)})
    return result


def plan(db, change, grant=None):
    cap, model = ACTIONS[change.action]
    if {"request_id","reason"} & change.payload.keys():
        raise HTTPException(422,"Use top-level request_id and reason")
    try:
        req = model.model_validate(change.payload | {"request_id":change.request_id,
                                    "reason":change.reason}, strict=True)
    except ValidationError:
        raise HTTPException(422,"Invalid project change payload") from None
    if change.action == "change_task_status" and req.status == "done":
        cap = "task.complete"
    if not req.reason.strip() or (hasattr(req,"title") and not req.title.strip()):
        raise HTTPException(422,"Meaningful title and reason required")
    if change.action=="create_task" and req.project_id!=change.target_id:
        raise HTTPException(422,"Task project and target must match")
    if change.target_id is None:
        if change.action!="create_task" or change.expected_version!="unassigned":
            raise HTTPException(422,"Target required")
        target = policy.Resource("project:unassigned","human")
    else:
        table = "tasks" if change.action=="change_task_status" else "projects"
        item = db.execute(f"SELECT * FROM {table} WHERE id=?",(change.target_id,)).fetchone()
        if item is None:
            raise HTTPException(404,"Target unavailable")
        item = dict(item)
        target = resource("task" if table=="tasks" else "project",item)
        if grant is not None and policy.decision(db,*grant,cap,(target,))=="deny":
            raise HTTPException(403,"Operation not granted")
        if version(db,table,item)!=change.expected_version:
            raise HTTPException(409,"Project revision changed")
    return cap, target, req


def apply(db, change, member, req):
    # Existing domain service retains task status, draft status, and activity semantics.
    internal = "collab:" + digest([member,change.request_id])
    write_agent_change(db,change.action,req.model_copy(update={"request_id":internal}),
                       "agent:collaboration:"+member,change.target_id)
    cap = "task.complete" if change.action == "change_task_status" and req.status == "done" else ACTIONS[change.action][0]
    audit(db,member,cap,str(change.target_id),"applied")
    # Do not leak a whole project/task body to a write-only grant.
    return {"state":"applied"}


def activity_plan(db, grant, project_id=None, limit=100, *, allow_approval=False, summary=False):
    """Keep historical and current entity scopes; omit deleted entities."""
    from app.agent_api import history_data
    result=[]; claims=[]
    tables={"project":"projects","task":"tasks","milestone":"milestones","feature":"features"}
    def eligible(row_claims):
        modes=[policy.decision(db,*grant,cap,(scope,)) for cap,scope in row_claims]
        return "deny" not in modes and (allow_approval or "approval" not in modes)
    if project_id is not None and not eligible([("project.read",policy.Resource("project:"+str(project_id),"human"))]):
        raise HTTPException(404,"Project unavailable")
    for event in history_data(db,project_id):
        entity=event.get("entity_type")
        table=tables.get(entity)
        if not table or event.get("entity_id") is None:
            continue
        target=db.execute(f"SELECT * FROM {table} WHERE id=?",(event["entity_id"],)).fetchone()
        if target is None:
            continue
        target=dict(target)
        original=db.execute("SELECT project_id FROM ai_collab_activity_origins WHERE activity_id=?",(event["id"],)).fetchone()
        pid=original[0] if original else event.get("project_id")
        event_scope=policy.Resource("activity:"+str(event["id"]),"human",
            ("project:"+str(pid),) if pid is not None else ("project:unassigned",))
        target_scope=resource(entity,target)
        row_claims=[("activity.list",event_scope),("activity.read",event_scope),(entity+".read",target_scope)]
        if summary:
            row_claims.append(("activity.summary",event_scope))
        if pid is not None:
            row_claims.append(("project.read",policy.Resource("project:"+str(pid),"human")))
        if not eligible(row_claims):
            continue
        claims.extend(row_claims)
        result.append(event)
        if len(result)>=limit:
            break
    if summary:
        counts={}
        for item in result:
            counts[item["action"]]=counts.get(item["action"],0)+1
        body={"total":len(result),"actions":[{"action":k,"count":v} for k,v in sorted(counts.items())],
              "source":"Authorized recent activity events; agent_note is a self-reported note, not completion."}
    else:
        body={"items":result}
    return body,claims


def activity(db, grant, project_id=None, limit=100, *, summary=False):
    return activity_plan(db,grant,project_id,limit,summary=summary)[0]
