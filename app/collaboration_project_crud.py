"""Additional validated project CRUD actions in the same approval pipeline.

Human acceptance remains human-only; destructive cascades are refused until
all affected resources can be independently reviewed and authorized.
"""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from app import ai_collaboration as policy, collaboration_projects as projects
from app.collaboration_records import audit, digest
from app import studio, collaboration_studio as studio_ops
from app.engagement import write_activity
from app.storage import utcnow
from app.roadmap import MilestoneIn, FeatureIn, ensure_milestone

OPS = {
    "create_project": ("project.create","projects"),
    "edit_project": ("project.update","projects"),
    "reorder_project": ("project.reorder","projects"),
    "delete_project": ("project.delete","projects"),
    "archive_project": ("project.archive","projects"),
    "record_activity": ("activity.record","projects"),
    "edit_task": ("task.update","tasks"),
    "delete_task": ("task.delete","tasks"),
    "create_milestone": ("milestone.create","projects"),
    "edit_milestone": ("milestone.update","milestones"),
    "complete_milestone": ("milestone.complete","milestones"),
    "delete_milestone": ("milestone.delete","milestones"),
    "edit_feature_draft": ("feature.update_draft","features"),
    "submit_feature_review": ("feature.submit_review","features"),
    "update_feature_status": ("feature.update_status","features"),
    "delete_feature": ("feature.delete","features"),
}
SINGULAR = {"projects":"project","tasks":"task","milestones":"milestone","features":"feature"}


class CRUDChange(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True)
    action: Literal["create_project","edit_project","reorder_project","delete_project","archive_project","record_activity",
        "edit_task","delete_task","create_milestone","edit_milestone","complete_milestone",
        "delete_milestone","edit_feature_draft","submit_feature_review","update_feature_status","delete_feature"]
    target_id: int | None = Field(default=None,ge=1,le=2**63-1)
    expected_version: str = Field(min_length=1,max_length=64)
    payload: dict
    request_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{12,100}$")
    reason: str = Field(min_length=12,max_length=1200)


def invalid(message):
    raise HTTPException(422,message)


def validated(model,payload):
    try:
        return model.model_validate(payload,strict=True).model_dump()
    except ValidationError:
        invalid("Invalid project fields")


def merge(model,old,payload):
    return validated(model,{k:old[k] for k in model.model_fields if k in old}|payload)


def plan(db,change,grant=None):
    from app.main import ProjectIn, TaskIn
    action,p=change.action,change.payload
    cap,table=OPS[action]
    old=None
    extra_claims=[]
    affected=[]
    if not change.reason.strip():
        invalid("Meaningful reason required")
    if action=="create_project":
        if change.target_id is not None or change.expected_version!="workspace":
            invalid("Project creation requires workspace context")
        targets=[policy.Resource("project:workspace","human")]
    else:
        if change.target_id is None:
            invalid("Target required")
        old=db.execute(f"SELECT * FROM {table} WHERE id=?",(change.target_id,)).fetchone()
        if not old:
            raise HTTPException(404,"Target unavailable")
        old=dict(old)
        targets=[projects.resource(SINGULAR[table],old)]
        if grant is not None and policy.decision(db,*grant,cap,targets)=="deny":
            raise HTTPException(403,"Operation not granted")
        if projects.version(db,table,old)!=change.expected_version:
            raise HTTPException(409,"Project revision changed")
    if action=="create_project":
        values=validated(ProjectIn,p)
        if values["status"]=="archived":
            invalid("Create project before archiving")
    elif action=="edit_project":
        values=merge(ProjectIn,old,p)
        if (old["status"]=="archived")!=(values["status"]=="archived"):
            invalid("Use archive_project to change archival status")
    elif action=="archive_project":
        if set(p)!={"status"} or p["status"] not in ("archived","active","planned","paused","ready"):
            invalid("Choose archived or a valid restoration status")
        if (old["status"]=="archived")==(p["status"]=="archived"):
            invalid("Archive or restore only; use edit_project for ordinary status changes")
        values={"status":p["status"]}
    elif action=="record_activity":
        if set(p)!={"text"} or not isinstance(p["text"],str) or not 1<=len(p["text"].strip())<=1500:
            invalid("A bounded activity note is required")
        values={"text":p["text"].strip()}
    elif action=="reorder_project":
        if set(p)!={"position"} or type(p["position"]) is not int or not 0<=p["position"]<=2**31-1:
            invalid("Valid position required")
        values=p
    elif action=="edit_task":
        values=merge(TaskIn,old,p)
        if values["status"]!=old["status"]:
            invalid("Use the separate task status operation")
        if values["project_id"]!=old["project_id"]:
            dest=values["project_id"]
            if dest is not None and not db.execute("SELECT 1 FROM projects WHERE id=?",(dest,)).fetchone():
                invalid("Project unavailable")
            targets.append(policy.Resource("project:"+str(dest) if dest is not None else "project:unassigned","human"))
    elif action=="create_milestone":
        values=validated(MilestoneIn,p)
        if values["status"]=="done":
            invalid("Create milestone before completing")
        values["project_id"]=old["id"]
    elif action=="edit_milestone":
        values=merge(MilestoneIn,old,p)
        if values["status"]!=old["status"] and values["status"]=="done":
            invalid("Use complete_milestone")
    elif action=="complete_milestone":
        if p:
            invalid("Completion accepts no payload")
        values={"status":"done"}
    elif action=="edit_feature_draft":
        if old["status"]!="draft":
            invalid("Only draft content may be edited")
        if set(p)-{"title","description","acceptance_criteria","milestone_id","evidence_url"}:
            invalid("Only draft fields may be edited")
        values=merge(FeatureIn,old,p)
        milestone_id = values["milestone_id"]
        ensure_milestone(db, milestone_id, old["project_id"])
        if milestone_id != old["milestone_id"]:
            if old["milestone_id"] is not None:
                extra_claims.append(("feature.unlink_milestone", (targets[0],)))
            if milestone_id is not None:
                targets.append(policy.Resource("milestone:"+str(milestone_id),"human",("project:"+str(old["project_id"]),)))
        values={k:values[k] for k in ("title","description","acceptance_criteria","milestone_id","evidence_url")}
    elif action in ("submit_feature_review","update_feature_status"):
        if old["status"]=="accepted":
            raise HTTPException(403,"Human-accepted features are human-managed")
        if action=="submit_feature_review":
            if p: invalid("Review submission accepts no payload")
            values={"status":"review"}
        else:
            if set(p)!={"status"} or p["status"] not in ("draft","planned","doing","blocked"):
                invalid("Use review submission for review; human acceptance is not an AI action")
            values=p
    else:
        values={}
        if action in ("delete_project","delete_milestone"):
            if set(p)-{"cascade_context"}:
                invalid("Deletion accepts only cascade_context")
            affected,extra_claims=cascade_plan(db,grant,table,old)
            if affected and p.get("cascade_context")!=digest(affected):
                raise HTTPException(409,"Dependent records changed; obtain a fresh deletion preview")
        elif p:
            invalid("Deletion accepts no payload")
        if action=="delete_feature" and old["status"]=="accepted":
            raise HTTPException(403,"Human-accepted features are human-managed")
    return cap,targets,(table,old,values,extra_claims,affected)


def apply(db,change,member,planned):
    table,old,values,_,affected=planned
    action=change.action
    now=utcnow()
    entity=SINGULAR[table]
    if action=="record_activity":
        write_activity(db,old["id"],"project",old["id"],"agent_note",
                       actor="agent:collaboration:"+member,detail=values["text"])
        audit(db,member,"activity.record",str(old["id"]),"applied")
        return {"state":"applied","entity_id":old["id"],"note":"Self-reported note, not task completion"}
    if action in ("create_project","create_milestone"):
        table="projects" if action=="create_project" else "milestones"
        entity=SINGULAR[table]
        values=dict(values)
        if action=="create_project":
            values["position"]=db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM projects").fetchone()[0]
        else:
            values["position"]=db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM milestones WHERE project_id=?",(values["project_id"],)).fetchone()[0]
        values.update(created_at=now,updated_at=now)
        cols=tuple(values)
        eid=db.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",tuple(values.values())).lastrowid
        pid=eid if entity=="project" else values["project_id"]
    elif action.startswith("delete_"):
        eid=old["id"]
        pid=None if entity=="project" else old.get("project_id")
        # Match existing human delete behavior: detach tasks and Studio files;
        # project milestones/features are removed; milestone features are detached.
        # Explicit writes retain Studio history and task revisions.
        for item in affected:
            if item["table"]=="tasks":
                db.execute("UPDATE tasks SET project_id=NULL,updated_at=? WHERE id=?",(now,item["id"]))
            elif item["table"]=="studio_entries":
                current=studio.get_entry(db,item["id"])
                studio.update_entry(db,item["id"],{"expected_revision":current["revision"],"project_id":None},
                                    actor="agent:collaboration:"+member)
            elif action=="delete_milestone" and item["table"]=="features":
                db.execute("UPDATE features SET milestone_id=NULL,updated_at=? WHERE id=?",(now,item["id"]))
        db.execute(f"DELETE FROM {table} WHERE id=?",(eid,))
    else:
        eid=old["id"]
        pid=eid if entity=="project" else values.get("project_id",old.get("project_id"))
        values=dict(values)|{"updated_at":now}
        cols=tuple(values)
        db.execute(f"UPDATE {table} SET {','.join(k+'=?' for k in cols)} WHERE id=?",(*values.values(),eid))
    write_activity(db,pid,entity,eid,action,actor="agent:collaboration:"+member,detail=change.reason)
    audit(db,member,OPS[action][0],str(eid),"applied")
    return {"state":"applied","entity_id":eid}


def cascade_plan(db,grant,table,old):
    """Enumerate all side effects; read authorization is mandatory before preview."""
    if grant is None:
        raise HTTPException(403,"Cascade identity required")
    target=projects.resource(SINGULAR[table],old)
    if policy.decision(db,*grant,SINGULAR[table]+".read",(target,))!="direct":
        raise HTTPException(404,"Target unavailable")
    affected=[]
    claims=[]
    specs=(("tasks","project_id","task.update","detach"),
           ("milestones","project_id","milestone.delete","delete"),
           ("features","project_id","feature.delete","delete"),
           ("studio_entries","project_id",None,"detach")) if table=="projects" else (
           ("features","milestone_id","feature.unlink_milestone","detach"),)
    for child,column,cap,effect in specs:
        for row in db.execute(f"SELECT * FROM {child} WHERE {column}=? ORDER BY id",(old["id"],)):
            item=dict(row)
            if child=="studio_entries":
                entry=studio.get_entry(db,item["id"],trash=True)
                if entry["deleted_at"]:
                    raise HTTPException(409,"Restore or manually detach the associated trash entry first")
                if not studio_ops.readable(db,grant,entry):
                    raise HTTPException(403,"Dependent records are not all authorized")
                scope=studio_ops.resource(db,entry)
                capability=studio_ops.group(entry)+".update"
                version=studio_ops.context(db,entry)
                title=entry["name"]
            else:
                entity=SINGULAR[child]
                scope=projects.resource(entity,item)
                if policy.decision(db,*grant,entity+".read",(scope,))!="direct":
                    raise HTTPException(403,"Dependent records are not all authorized")
                if child=="features" and item["status"]=="accepted":
                    raise HTTPException(403,"Human-accepted features require human management")
                capability=cap
                version=projects.version(db,child,item)
                title=item["title"]
            targets=(scope,)
            if child=="tasks":
                targets+=(policy.Resource("project:unassigned","human"),)
            claims.append((capability,targets))
            affected.append({"table":child,"id":item["id"],"effect":effect,"title":title,"version":version})
    # Activity rows are retained by the existing foreign key; their project link
    # is cleared. Do not return their private text in a cascade preview.
    return affected,claims


def deletion_preview(db,grant,entity,identifier):
    table={"project":"projects","milestone":"milestones"}[entity]
    old=db.execute(f"SELECT * FROM {table} WHERE id=?",(identifier,)).fetchone()
    if old is None:
        raise HTTPException(404,"Target unavailable")
    old=dict(old)
    affected,claims=cascade_plan(db,grant,table,old)
    target=projects.resource(entity,old)
    modes=[policy.decision(db,*grant,entity+".delete",(target,))]
    modes.extend(policy.decision(db,*grant,cap,targets) for cap,targets in claims)
    if "deny" in modes:
        raise HTTPException(403,"Deletion is not granted for every affected record")
    return {"expected_version":projects.version(db,table,old),"cascade_context":digest(affected),
            "affected":affected,"mode":"approval" if "approval" in modes else "direct"}
