"""One-time owner-approved disclosure of an exact resource/version.

Broad lists keep filtering out approval-only rows. This explicit ticket flow
does not grant blanket temporary rights, store the disclosed body, or alter
the member's configured policy. Redeem only from the initiating OAuth family.
"""
import base64
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import ai_collaboration as policy, studio
from app import collaboration_records as records, collaboration_projects as projects
from app import collaboration_studio as studio_ops
from app.collaboration_identity import family_active
from app.collaboration_activity import summarize_activity, own_audit
from app.storage import utcnow
from app.studio_agent import _build_artifact


class AccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["project","task","milestone","feature","record","studio","studio_version","studio_export","attachment","project_list","record_list","studio_list","studio_backup","attachment_list","version_list","studio_search","studio_trash","project_activity","project_activity_summary","heatmap","report","work_summary"]
    target_id: str = Field(min_length=1,max_length=100)
    revision: int | None = Field(default=None,ge=1,le=2**63-1)
    format: Literal["json","source","md","html","csv","xlsx","svg","png"] | None = None
    attachment_id: str | None = Field(default=None,max_length=100)
    day: str | None = Field(default=None,max_length=10)
    query: str | None = Field(default=None,min_length=1,max_length=200)
    start: str | None = Field(default=None,max_length=10)
    end: str | None = Field(default=None,max_length=10)
    request_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{12,100}$")

    @model_validator(mode="after")
    def fields(self):
        if (self.revision is not None)!=(self.kind in ("studio_version","studio_export")):
            raise ValueError("Revision required only for historical read or export")
        if (self.format is not None)!=(self.kind=="studio_export"):
            raise ValueError("Format required only for export")
        if (self.attachment_id is not None)!=(self.kind=="attachment"):
            raise ValueError("Attachment ID required only for attachment")
        if self.day is not None and (self.kind!="record_list" or date.fromisoformat(self.day).isoformat()!=self.day):
            raise ValueError("Day is only valid for record list")
        if self.kind in ("project_list","project_activity","project_activity_summary") and self.target_id!="workspace" and (not self.target_id.isascii() or not self.target_id.isdecimal() or not 1<=int(self.target_id)<=2**63-1):
            raise ValueError("Invalid project list scope")
        if (self.query is not None)!=(self.kind=="studio_search"):
            raise ValueError("Query required only for Studio search")
        if self.kind in ("heatmap","report"):
            if self.target_id!="self" or self.start is None or self.end is None:
                raise ValueError("Self and date range required")
        elif self.start is not None or self.end is not None:
            raise ValueError("Date range is only valid for heatmap or report")
        if self.kind=="work_summary" and self.target_id!="self":
            raise ValueError("Work summary only supports self")
        if self.kind=="studio_trash" and self.target_id!="root":
            raise ValueError("Trash list uses root")
        if self.kind in ("project","task","milestone","feature"):
            if not self.target_id.isascii() or not self.target_id.isdecimal() or not 1<=int(self.target_id)<=2**63-1:
                raise ValueError("Invalid project resource ID")
        return self


def member(db,grant):
    value=policy.resolve_member(db,*grant)
    if value is None:
        raise HTTPException(403,"Grant unavailable")
    return value


def revision(db,actor):
    return db.execute("SELECT revision FROM ai_collab_members WHERE id=?",(actor,)).fetchone()[0]


def combine(db,grant,claims):
    modes=[policy.decision(db,*grant,cap,(resource,)) for cap,resource in claims]
    if not modes or "deny" in modes:
        raise HTTPException(404,"Requested resource unavailable")
    return "approval" if "approval" in modes else "direct"


def eligible(db,grant,claims):
    return all(policy.decision(db,*grant,cap,(resource,))!="deny" for cap,resource in claims)


def studio_read_claims(db,entry):
    return [(studio_ops.group(d)+".read",studio_ops.resource(db,d))
            for d in [entry,*studio_ops.dependency_entries(db,entry)]]


def list_plan(db,grant,req,actor):
    """Snapshot rows with non-denied list/read claims; owner sees exact selection."""
    claims=[]
    items=[]
    preview=[]
    ident=req.target_id
    if req.kind=="project_list":
        from app.agent_api import snapshot_data
        result={}
        data=snapshot_data(db,None if ident=="workspace" else int(ident))
        for table,kind in (("projects","project"),("tasks","task"),("milestones","milestone"),("features","feature")):
            result[table]=[]
            for item in data[table]:
                target=projects.resource(kind,item)
                row_claims=[(kind+".list",target),(kind+".read",target)]
                if eligible(db,grant,row_claims):
                    claims.extend(row_claims)
                    result[table].append(item|{"mcp_version":projects.version(db,table,item)})
                    preview.append({"kind":kind,"id":item["id"],"title":item.get("name",item.get("title"))})
        return claims,result,preview
    if req.kind=="studio_trash":
        for entry in studio.list_entries(db,trash=True):
            group=studio_ops.trash_group(db,entry)
            if not group:
                continue
            row_claims=[(cap,studio_ops.resource(db,d)) for d in group
                         for cap in ("studio.trash.list",studio_ops.group(d)+".read")]
            if not eligible(db,grant,row_claims):
                continue
            claims.extend(row_claims)
            item={k:entry[k] for k in ("id","name","kind","revision","deleted_at")} | {"mcp_context":studio_ops.trash_context(db,entry,group)}
            items.append(item)
            preview.append({"id":entry["id"],"name":entry["name"],"revision":entry["revision"]})
            if len(items)>=200: break
        return claims,{"items":items},preview
    if req.kind=="record_list":
        if ident not in records.KINDS:
            raise HTTPException(422,"Unsupported record kind")
        caps={records.read_capability(ident)}
        if ident+".read" in policy.CAPABILITIES:
            caps.add(ident+".read")
        for row in db.execute("""SELECT * FROM ai_collab_records WHERE kind=? AND deleted=0
            AND (? IS NULL OR day=?) ORDER BY day DESC,created_at DESC,id""",(ident,req.day,req.day)):
            if not records.visible_shared(row,actor):
                continue
            row_claims=[(cap,records.resource(row)) for cap in sorted(caps)]
            if eligible(db,grant,row_claims):
                claims.extend(row_claims)
                items.append(records.view(row))
                preview.append({"id":row["id"],"owner":row["owner"],"day":row["day"]})
            if len(items)>=200: break
    else:
        if ident=="root":
            entries=studio.list_entries(db)
        else:
            folder=studio.get_entry(db,ident)
            if folder["kind"]!="folder":
                raise HTTPException(404,"Studio folder unavailable")
            entries=[folder,*studio_ops.descendants(db,folder)]
        for entry in entries:
            try:
                row_claims=studio_read_claims(db,entry)+[(studio_ops.group(entry)+".list",studio_ops.resource(db,entry))]
                if req.kind=="studio_search":
                    if entry["kind"]=="folder": continue
                    row_claims.append(("studio.file.search",studio_ops.resource(db,entry)))
                    query=req.query.casefold()
                    if query not in entry["name"].casefold() and not (isinstance(entry["content"],str) and query in entry["content"].casefold()):
                        continue
                if not eligible(db,grant,row_claims):
                    continue
                output=studio_ops.output(db,grant,entry)
            except HTTPException:
                continue
            claims.extend(row_claims)
            items.append(output)
            preview.append({"id":entry["id"],"name":entry["name"],"revision":entry["revision"]})
            if len(items)>=200: break
    return claims,{"items":items},preview


def plan(db,grant,req):
    actor=member(db,grant)
    claims=[]
    all_deps={}
    artifact=None
    body=None
    ident=req.target_id
    summary={"kind":req.kind,"target_id":ident}
    if req.kind in ("project_list","record_list","studio_list","studio_search","studio_trash"):
        claims,body,preview=list_plan(db,grant,req,actor)
        summary["items"]=preview
    elif req.kind in ("project_activity","project_activity_summary"):
        body,claims=projects.activity_plan(db,grant,None if ident=="workspace" else int(ident),
            allow_approval=True,summary=req.kind=="project_activity_summary")
        summary["event_count"]=body.get("total",len(body.get("items",[])))
    elif req.kind in ("heatmap","report","work_summary"):
        cap={"heatmap":"daily.heatmap.read","report":"shared.report.read","work_summary":"audit.read_own"}[req.kind]
        claims.append((cap,policy.Resource("owner:"+actor,actor)))
        combine(db,grant,claims)
        body=own_audit(db,actor) if req.kind=="work_summary" else summarize_activity(db,actor,req.start,req.end)
        summary.update(owner=actor,start=req.start,end=req.end)
    elif req.kind=="studio_backup":
        raw,claims,preview=studio_ops.backup_prepare(db,grant,ident,allow_approval=True)
        artifact=("backup",raw,"application/zip","daylight-scoped-backup.zip")
        summary["items"]=preview
    elif req.kind in ("project","task","milestone","feature"):
        table={"project":"projects","task":"tasks","milestone":"milestones","feature":"features"}[req.kind]
        row=db.execute(f"SELECT * FROM {table} WHERE id=?",(int(ident),)).fetchone()
        if row is None:
            raise HTTPException(404,"Requested resource unavailable")
        item=dict(row)
        claims.append((req.kind+".read",projects.resource(req.kind,item)))
        # The target itself can be approved, but unrelated parent metadata is
        # never implicitly granted by the ticket.
        body=item|{"mcp_version":projects.version(db,table,item)}
        summary["title"]=item.get("name",item.get("title"))
    elif req.kind=="record":
        row=db.execute("SELECT * FROM ai_collab_records WHERE id=? AND deleted=0",(ident,)).fetchone()
        if not row or not records.visible_shared(row,actor):
            raise HTTPException(404,"Requested resource unavailable")
        cap=row["kind"]+".read"
        if cap not in policy.CAPABILITIES:
            cap=records.read_capability(row["kind"])
        claims.append((cap,records.resource(row)))
        body=records.view(row)
        summary.update(owner=row["owner"],record_kind=row["kind"],day=row["day"])
    else:
        current=studio.get_entry(db,ident)
        scope=studio_ops.resource(db,current)
        claims.append((studio_ops.group(current)+".read",scope))
        combine(db,grant,claims)
        entry=current
        if req.kind in ("studio_version","studio_export") and req.revision!=current["revision"]:
            claims.append(("studio.version.read",scope))
            combine(db,grant,claims)
            entry=current|studio.version_content(db,ident,req.revision)
        elif req.kind=="studio_version":
            claims.append(("studio.version.read",scope))
        deps=studio_ops.dependency_entries(db,current)
        if entry is not current:
            deps+=studio_ops.dependency_entries(db,entry)
        all_deps={d["id"]:d for d in deps}
        for dep in all_deps.values():
            claims.append((studio_ops.group(dep)+".read",studio_ops.resource(db,dep)))
        if req.kind=="studio_export":
            if entry["kind"]=="folder":
                raise HTTPException(422,"Folders cannot be exported as files")
            for d in [entry,*all_deps.values()]:
                claims.append(("studio.file.export",studio_ops.resource(db,d)))
            source=entry["content"].get("source") if entry["kind"]=="chart" and req.format in ("svg","png") else None
            related=[studio.get_entry(db,source["file_id"])] if source else []
            artifact=("export",entry,related,req.format)
        elif req.kind=="attachment":
            claims.append(("studio.attachment.read",scope))
            row=db.execute("SELECT name,content_type,size,sha256,data FROM studio_attachments WHERE entry_id=? AND id=?",
                           (ident,req.attachment_id)).fetchone()
            if not row:
                raise HTTPException(404,"Requested resource unavailable")
            raw=bytes(row["data"])
            artifact=("attachment",raw,row["content_type"],row["name"])
            summary.update(attachment_id=req.attachment_id,attachment_name=row["name"],size=row["size"])
        elif req.kind=="attachment_list":
            claims.append(("studio.attachment.list",scope))
            body={"items":[dict(row) for row in db.execute(
                "SELECT id,name,content_type,size,sha256,created_at FROM studio_attachments WHERE entry_id=? ORDER BY created_at,id",(ident,))]}
        elif req.kind=="version_list":
            claims.append(("studio.version.list",scope))
            items=[]
            for row in db.execute("SELECT revision,created_at FROM studio_versions WHERE entry_id=? ORDER BY revision DESC",(ident,)):
                try:
                    historical=current|studio.version_content(db,ident,row["revision"])
                    historical_claims=studio_read_claims(db,historical)
                    if not eligible(db,grant,historical_claims): continue
                except HTTPException:
                    continue
                claims.extend(historical_claims)
                items.append(dict(row))
                if len(items)>=200: break
            body={"items":items}
        else:
            body=studio_ops.output(db,grant,entry)
            if req.kind=="studio_version":
                body["revision"]=req.revision
        summary.update(title=entry["name"],revision=req.revision or entry["revision"],format=req.format)
        summary["dependency_ids"]=sorted(all_deps)
    mode=combine(db,grant,claims)
    # Fingerprint includes exact payload, dependencies' current states,
    # scope keys/ancestry, and binary bytes or render inputs.
    source=body
    if artifact:
        source=([artifact[0],hashlib.sha256(artifact[1]).hexdigest(),*artifact[2:]]
                if artifact[0] in ("attachment","backup") else list(artifact))
    if body is not None and len(records.canonical(body).encode("utf-8"))>8_000_000:
        raise HTTPException(413,"Disclosure exceeds response budget; select a smaller scope")
    manifest=records.digest([source,sorted((cap,r.key,r.owner,r.ancestors) for cap,r in claims),
                            sorted((d["id"],d["revision"],studio_ops.context(db,d))
                                   for d in all_deps.values()) if req.kind.startswith("studio") or req.kind=="attachment" else []])
    return mode,manifest,summary,body,artifact


def request_access(db,grant,req):
    actor=member(db,grant)
    records.prune_requests(db)
    proposal=req.model_dump(mode="json")
    fingerprint=records.digest(proposal)
    prev=db.execute("SELECT * FROM ai_collab_requests WHERE member_id=? AND request_id=?",
                    (actor,req.request_id)).fetchone()
    if prev:
        if (prev["issuer"],prev["family"])!=grant or prev["fingerprint"]!=fingerprint or prev["policy_revision"]!=revision(db,actor):
            raise HTTPException(409,"Request ID or policy changed")
        return {"request":prev["id"],"state":prev["state"],"expires_at":prev["expires_at"]}
    mode,manifest,summary,_,_=plan(db,grant,req)
    if mode!="approval":
        raise HTTPException(409,"Use the directly authorized read or export tool")
    ticket=str(uuid4())
    expiry=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat(timespec="seconds")
    before={"disclosure":summary,"manifest":manifest}
    records.pending_budget(db,actor,proposal,before)
    db.execute("""INSERT INTO ai_collab_requests
        (id,member_id,issuer,family,request_id,fingerprint,proposal,capability,policy_revision,state,expires_at,before_json)
        VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?)""",
        (ticket,actor,*grant,req.request_id,fingerprint,records.canonical(proposal),
         "access."+req.kind,revision(db,actor),expiry,records.canonical(before)))
    records.audit(db,actor,"access."+req.kind,ticket,"pending")
    return {"request":ticket,"state":"pending","expires_at":expiry}


def checked(db,grant,ticket,state):
    actor=member(db,grant)
    op=db.execute("SELECT * FROM ai_collab_requests WHERE id=? AND member_id=? AND issuer=? AND family=?",
                  (ticket,actor,*grant)).fetchone()
    if not op or not op["capability"].startswith("access."):
        raise HTTPException(404,"Access request unavailable")
    if op["expires_at"]<=utcnow():
        raise HTTPException(410,"Access request expired")
    if op["policy_revision"]!=revision(db,actor) or op["state"]!=state:
        raise HTTPException(409,"Access request or policy changed")
    req=AccessRequest.model_validate_json(op["proposal"])
    result=plan(db,grant,req)
    if result[0]!="approval" or result[1]!=json.loads(op["before_json"])["manifest"]:
        raise HTTPException(409,"Disclosure source changed; request again")
    return op,result


def approve(db,op):
    grant=(op["issuer"],op["family"])
    if not family_active(*grant):
        raise HTTPException(403,"Grant revoked")
    checked(db,grant,op["id"],"pending")
    db.execute("UPDATE ai_collab_requests SET state='approved' WHERE id=?",(op["id"],))
    records.audit(db,"human",op["capability"],op["id"],"approved")
    return {"state":"approved"}


def materialize(result):
    _,_,_,body,artifact=result
    if artifact is None:
        return {"state":"disclosed","data":body}
    if artifact[0]=="export":
        raw,media,name=_build_artifact(*artifact[1:])
    else:
        _,raw,media,name=artifact
    if len(raw)>4_000_000:
        raise HTTPException(413,"Disclosure exceeds download budget")
    return {"state":"disclosed","file":{"file_name":name,"content_type":media,
                                        "data_base64":base64.b64encode(raw).decode("ascii")}}


def consume(db,grant,ticket,manifest):
    op,result=checked(db,grant,ticket,"approved")
    if result[1]!=manifest:
        raise HTTPException(409,"Disclosure source changed")
    db.execute("UPDATE ai_collab_requests SET state='consumed',proposal='null',before_json='null' WHERE id=?",(ticket,))
    records.audit(db,op["member_id"],op["capability"],ticket,"applied")
