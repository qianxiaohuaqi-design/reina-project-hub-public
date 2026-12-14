"""Studio resource resolution and selected operations for member policy mode."""
import base64
import binascii
import hashlib
from uuid import uuid4
from app.storage import utcnow
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import ai_collaboration as policy, studio
from app.collaboration_records import audit, digest


class StudioChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["create","import","update","rename","move","delete","restore_version","restore","convert","attachment_create","attachment_delete","backup_import","diagram_patch"]
    target_id: str | None = Field(default=None,max_length=100)
    expected_revision: int = Field(ge=0,le=2**63-1)
    expected_context: str = Field(pattern=r"^[a-f0-9]{64}$")
    payload: dict
    request_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{12,100}$")


def key(entry):
    return ("dir:" if entry["kind"]=="folder" else "file:")+entry["id"]


def resource(db, entry):
    ancestors = ["studio:root"]
    parent = entry["parent_id"]
    seen = {entry["id"]}
    while parent is not None:
        if parent in seen or len(seen)>32:
            raise HTTPException(409,"Invalid Studio ancestry")
        seen.add(parent)
        item = studio.get_entry(db,parent,trash=True)
        ancestors.append(key(item))
        parent = item["parent_id"]
    return policy.Resource(key(entry),"human",tuple(ancestors))


def root():
    return policy.Resource("studio:root","human")


def group(entry):
    return "studio.directory" if entry["kind"]=="folder" else "studio.file"


def granted(db,grant,cap,targets):
    return policy.decision(db,*grant,cap,targets)=="direct"


def refs(entry):
    result = set(entry.get("references",[]))
    if entry["kind"]=="chart" and (source:=entry["content"].get("source")):
        result.add(source["file_id"])
    return result


def dependency_entries(db,entry):
    seen = {entry.get("id")}
    pending = refs(entry)
    result = []
    while pending:
        identifier = pending.pop()
        if identifier in seen:
            continue
        seen.add(identifier)
        target = studio.get_entry(db,identifier)
        result.append(target)
        pending.update(refs(target)-seen)
    return result


def readable(db,grant,entry):
    if not granted(db,grant,group(entry)+".read",(resource(db,entry),)):
        return False
    try:
        return all(granted(db,grant,group(dep)+".read",(resource(db,dep),))
                   for dep in dependency_entries(db,entry))
    except HTTPException:
        return False


def descendants(db, entry):
    if entry["kind"]!="folder":
        return []
    rows=db.execute("""WITH RECURSIVE tree(id) AS (
        SELECT id FROM studio_entries WHERE parent_id=? AND deleted_at IS NULL
        UNION SELECT e.id FROM studio_entries e JOIN tree t ON e.parent_id=t.id
        WHERE e.deleted_at IS NULL)
        SELECT id FROM tree ORDER BY id LIMIT ?""",(entry["id"],studio.MAX_ENTRIES+1)).fetchall()
    if len(rows)>studio.MAX_ENTRIES or any(row[0]==entry["id"] for row in rows):
        raise HTTPException(409,"Invalid or oversized directory tree")
    return [studio.get_entry(db,row[0]) for row in rows]


def context(db, entry):
    # Revisions of the target, source ancestry and all reachable dependencies
    # are included so an approval cannot survive a context-changing move.
    r = resource(db,entry)
    return digest([entry["id"],entry["revision"],r.ancestors,
                   sorted((d["id"],d["revision"],resource(db,d).ancestors)
                          for d in dependency_entries(db,entry)),
                   sorted((d["id"],d["revision"],resource(db,d).ancestors)
                          for d in descendants(db,entry))])


def output(db,grant,entry):
    result = dict(entry)
    if entry["parent_id"] and not granted(db,grant,"studio.directory.read",
              (resource(db,studio.get_entry(db,entry["parent_id"])),)):
        result["parent_id"]=None
    if entry["project_id"] and not granted(db,grant,"project.read",
              (policy.Resource("project:"+str(entry["project_id"]),"human"),)):
        result["project_id"]=None
    return result | {"mcp_context":context(db,entry)}


def list_visible(db,grant,query=None):
    result=[]
    for entry in studio.list_entries(db):
        if not readable(db,grant,entry):
            continue
        if not granted(db,grant,group(entry)+".list",(resource(db,entry),)):
            continue
        if query is not None:
            if entry["kind"]=="folder" or not granted(db,grant,"studio.file.search",(resource(db,entry),)):
                continue
            q=query.casefold()
            if q not in entry["name"].casefold() and not (isinstance(entry["content"],str) and q in entry["content"].casefold()):
                continue
        result.append(output(db,grant,entry))
        if len(result)>=200:
            break
    return {"items":result,"root_context":digest(["studio:root"])}


def read(db,grant,identifier):
    entry=studio.get_entry(db,identifier)
    if not readable(db,grant,entry):
        raise HTTPException(404,"Studio file unavailable")
    return output(db,grant,entry)


def versions(db,grant,identifier):
    entry=studio.get_entry(db,identifier)
    if not readable(db,grant,entry) or not granted(db,grant,"studio.version.list",(resource(db,entry),)):
        raise HTTPException(404,"Studio versions unavailable")
    items=[]
    for row in db.execute("SELECT revision,created_at FROM studio_versions WHERE entry_id=? ORDER BY revision DESC",(identifier,)):
        try:
            historical=entry|studio.version_content(db,identifier,row["revision"])
            if readable(db,grant,historical):
                items.append(dict(row))
        except HTTPException:
            continue
        if len(items)>=200: break
    return {"items":items}


def read_version(db,grant,identifier,revision):
    entry=studio.get_entry(db,identifier)
    if not readable(db,grant,entry) or not granted(db,grant,"studio.version.read",(resource(db,entry),)):
        raise HTTPException(404,"Studio version unavailable")
    historical=studio.version_content(db,identifier,revision)
    combined=entry|historical
    if not readable(db,grant,combined):
        raise HTTPException(404,"Studio version unavailable")
    if historical.get("project_id") and not granted(db,grant,"project.read",
            (policy.Resource("project:"+str(historical["project_id"]),"human"),)):
        historical["project_id"]=None
    return {"revision":revision,"snapshot":historical}


def plan(db,grant,change):
    p=change.payload
    if change.action=="restore":
        return plan_restore(db,grant,change)
    if change.action=="backup_import":
        return plan_backup_import(db,grant,change)
    entry=studio.get_entry(db,change.target_id) if change.target_id else None
    if entry and not readable(db,grant,entry):
        raise HTTPException(404,"Studio target unavailable")
    if entry:
        if entry["revision"]!=change.expected_revision or context(db,entry)!=change.expected_context:
            raise HTTPException(409,"Studio revision or context changed")
    elif change.action not in ("create","import") or change.expected_revision!=0 or change.expected_context!=digest(["studio:root"]):
        raise HTTPException(422,"Root creation requires root context")
    target=resource(db,entry) if entry else root()
    targets=[target]
    claims=[]
    affected=[]
    if change.action in ("create","import"):
        if entry and entry["kind"]!="folder":
            raise HTTPException(422,"Creation target must be a folder")
        if "parent_id" in p:
            raise HTTPException(422,"Use target_id for parent folder")
        if change.action=="import":
            from app.studio_formats import parse_import
            if set(p)!={"name","format","data_base64"} or p["format"] not in ("md","note","idea","csv","xlsx","json") or not isinstance(p["data_base64"],str):
                raise HTTPException(422,"Supported single-file import format and base64 required")
            if len(p["data_base64"])>1_400_000:
                raise HTTPException(413,"Import exceeds MCP input budget")
            try:
                raw=base64.b64decode(p["data_base64"],validate=True)
            except (ValueError,binascii.Error):
                raise HTTPException(422,"Invalid base64 import") from None
            if len(raw)>1_000_000:
                raise HTTPException(413,"Import exceeds MCP input budget")
            p=parse_import(p["format"],raw)|{"name":p["name"]}
        try:
            mutation=studio.CreateEntry.model_validate(p|{"parent_id":change.target_id},strict=True).model_dump()
        except ValidationError:
            raise HTTPException(422,"Invalid Studio create payload") from None
        if mutation["kind"] not in studio.KINDS:
            raise HTTPException(422,"Unsupported Studio kind")
        if mutation["content"] is None:
            mutation["content"]=studio.blank(mutation["kind"])
        candidate=mutation|{"id":None}
        cap="studio.file.import" if change.action=="import" else group(candidate)+".create"
    else:
        if entry is None:
            raise HTTPException(422,"File required")
        cap=group(entry)+"."+change.action
        mutation={"expected_revision":entry["revision"]}
        candidate=entry
        if change.action=="convert":
            from app.studio_formats import convert_content
            if set(p)!={"name","kind"} or not isinstance(p["name"],str) or not isinstance(p["kind"],str):
                raise HTTPException(422,"Conversion requires name and kind")
            cap="studio.file.convert"
            if entry["kind"]=="folder":
                raise HTTPException(422,"Only files may be converted")
            parent=studio.get_entry(db,entry["parent_id"]) if entry["parent_id"] else None
            dest=resource(db,parent) if parent else root()
            if entry["project_id"] and not granted(db,grant,"project.read",(policy.Resource("project:"+str(entry["project_id"]),"human"),)):
                raise HTTPException(403,"Associated project unavailable")
            claims.append(("studio.file.create",(dest,)))
            mutation={"name":studio.name_value(p["name"]),"kind":p["kind"],
                      "content":convert_content(db,entry,p["kind"]),"references":[entry["id"]],
                      "project_id":entry["project_id"],"parent_id":entry["parent_id"]}
            studio.validate_content(mutation["kind"],mutation["content"])
        elif change.action in ("attachment_create","attachment_delete"):
            if entry["kind"]=="folder":
                raise HTTPException(422,"Folder attachments unsupported")
            cap="studio.attachment."+("create" if change.action=="attachment_create" else "delete")
            if change.action=="attachment_create":
                from app.studio_formats import image_type
                if set(p)!={"name","data_base64"} or not isinstance(p["name"],str) or not isinstance(p["data_base64"],str):
                    raise HTTPException(422,"Attachment name and base64 required")
                if len(p["data_base64"])>2_800_000:
                    raise HTTPException(413,"Attachment exceeds input budget")
                try:
                    raw=base64.b64decode(p["data_base64"],validate=True)
                except (ValueError,binascii.Error):
                    raise HTTPException(422,"Invalid base64 attachment") from None
                if len(raw)>2*1024*1024:
                    raise HTTPException(413,"Attachment exceeds 2 MB")
                media=image_type(raw)
                existing=db.execute("SELECT COALESCE(SUM(size),0) FROM studio_attachments WHERE entry_id=?",(entry["id"],)).fetchone()[0]
                if existing+len(raw)>8*1024*1024:
                    raise HTTPException(413,"File attachment budget exceeded")
                studio.check_workspace_budget(db,len(raw))
                mutation={"name":studio.name_value(p["name"]),"raw":raw,"media":media}
            else:
                if set(p)!={"attachment_id"} or not isinstance(p["attachment_id"],str):
                    raise HTTPException(422,"Attachment ID required")
                row=db.execute("SELECT id,name,size,sha256 FROM studio_attachments WHERE entry_id=? AND id=?",(entry["id"],p["attachment_id"])).fetchone()
                if row is None:
                    raise HTTPException(404,"Attachment unavailable")
                mutation=dict(row)
                affected.append({"attachment":dict(row)})
        elif change.action=="diagram_patch":
            from app.studio_diagram import patch_graph
            if entry["kind"] not in ("mind","flow") or set(p)!={"operations"}:
                raise HTTPException(422,"Diagram operations require a graph file")
            cap="studio.file.update"
            mutation["content"]=patch_graph(entry["content"],p["operations"])
            candidate=entry|mutation
        elif change.action=="update":
            fields={"favorite","project_id"} if entry["kind"]=="folder" else {"content","references","favorite","project_id"}
            if not p or not set(p)<=fields:
                raise HTTPException(422,"Invalid Studio update fields")
            try:
                mutation=studio.UpdateEntry.model_validate(p|mutation,strict=True).model_dump(exclude_unset=True)
            except ValidationError:
                raise HTTPException(422,"Invalid Studio update payload") from None
            candidate=entry|mutation
        elif change.action=="rename":
            if set(p)!={"name"} or not isinstance(p["name"],str):
                raise HTTPException(422,"Name required")
            mutation["name"]=studio.name_value(p["name"])
        elif change.action=="move":
            if set(p)!={"parent_id","expected_destination_context"} or (p["parent_id"] is not None and not isinstance(p["parent_id"],str)):
                raise HTTPException(422,"Destination required")
            dest=studio.get_entry(db,p["parent_id"]) if p["parent_id"] else None
            if dest and (dest["kind"]!="folder" or not readable(db,grant,dest)):
                raise HTTPException(404,"Destination unavailable")
            dest_resource=resource(db,dest) if dest else root()
            dest_context=context(db,dest) if dest else digest(["studio:root"])
            if p["expected_destination_context"]!=dest_context:
                raise HTTPException(409,"Destination context changed")
            if dest and (dest["id"]==entry["id"] or key(entry) in dest_resource.ancestors):
                raise HTTPException(422,"Cannot move into the same directory tree")
            targets.append(dest_resource)
            # A moved file must remain permitted in its projected destination scope.
            new_ancestors=(dest_resource.key,*dest_resource.ancestors) if dest else ("studio:root",)
            targets.append(policy.Resource(key(entry),"human",new_ancestors))
            mutation["parent_id"]=p["parent_id"]
        elif change.action=="delete":
            if p:
                raise HTTPException(422,"Delete accepts no payload")
        elif change.action=="restore_version":
            if entry["kind"]=="folder" or set(p)!={"revision"} or type(p["revision"]) is not int:
                raise HTTPException(422,"Valid file version required")
            cap="studio.version.restore"
            if not granted(db,grant,"studio.version.read",(target,)):
                raise HTTPException(403,"Historical read permission required")
            mutation.update(studio.version_content(db,entry["id"],p["revision"]))
            candidate=entry|mutation
        if entry["kind"]=="folder" and change.action in ("move","delete"):
            for child in descendants(db,entry):
                if not readable(db,grant,child):
                    raise HTTPException(403,"Every affected descendant must be readable")
                child_resource=resource(db,child)
                child_targets=[child_resource]
                if change.action=="move":
                    prefix=child_resource.ancestors
                    boundary=prefix.index(key(entry))
                    projected=prefix[1:boundary+1]+new_ancestors
                    # resource() places studio:root at index zero.
                    child_targets.append(policy.Resource(key(child),"human",projected))
                claims.append((group(child)+"."+change.action,tuple(child_targets)))
                affected.append({"id":child["id"],"kind":child["kind"],"name":child["name"],"revision":child["revision"]})
    if change.action in ("create","import","update","restore_version","diagram_patch"):
        studio.validate_content(candidate["kind"],candidate["content"])
        studio.validate_diagram_refs(candidate)
        for dep in dependency_entries(db,candidate):
            if not readable(db,grant,dep):
                raise HTTPException(403,"Referenced file unavailable")
        pid=candidate.get("project_id")
        if pid and not granted(db,grant,"project.read",(policy.Resource("project:"+str(pid),"human"),)):
            raise HTTPException(403,"Associated project unavailable")
    return cap,targets,(mutation,entry,claims,affected)


def apply(db,change,member,planned):
    mutation,entry,_,_=planned
    actor="agent:collaboration:"+member
    if change.action=="backup_import":
        from app.studio_formats import restore_backup
        result=restore_backup(db,mutation["raw"],mutation["name"],change.target_id,actor=actor)
    elif change.action in ("create","import","convert"):
        result=studio.create_entry(db,mutation,actor=actor)
    elif change.action=="attachment_create":
        raw=mutation["raw"]
        aid=str(uuid4())
        db.execute("INSERT INTO studio_attachments VALUES (?,?,?,?,?,?,?,?)",
            (aid,entry["id"],mutation["name"],mutation["media"],len(raw),hashlib.sha256(raw).hexdigest(),raw,utcnow()))
        result=studio.touch_entry(db,entry,actor=actor)
        audit(db,member,"studio.attachment.create",aid,"applied")
        return {"state":"applied","entry_id":result["id"],"revision":result["revision"],"attachment_id":aid}
    elif change.action=="attachment_delete":
        db.execute("DELETE FROM studio_attachments WHERE entry_id=? AND id=?",(entry["id"],mutation["id"]))
        result=studio.touch_entry(db,entry,actor=actor)
    elif change.action=="restore":
        result=studio.change_trash(db,entry["id"],entry["revision"],True)
    elif change.action=="delete":
        result=studio.change_trash(db,entry["id"],entry["revision"],False)
    else:
        result=studio.update_entry(db,entry["id"],mutation,actor=actor)
    audit(db,member,"studio."+change.action,result["id"],"applied")
    return {"state":"applied","entry_id":result["id"],"revision":result["revision"]}


def export_inputs(db,grant,entry_id,revision,fmt):
    entry=studio.get_entry(db,entry_id)
    if entry["kind"]=="folder" or not readable(db,grant,entry):
        raise HTTPException(404,"Studio export unavailable")
    if revision!=entry["revision"]:
        if not granted(db,grant,"studio.version.read",(resource(db,entry),)):
            raise HTTPException(403,"Historical version not granted")
        entry=entry|studio.version_content(db,entry_id,revision)
    if not readable(db,grant,entry):
        raise HTTPException(404,"Studio export unavailable")
    deps=dependency_entries(db,entry)
    targets=(resource(db,entry),*(resource(db,d) for d in deps))
    if not granted(db,grant,"studio.file.export",targets):
        raise HTTPException(403,"Direct export permission required")
    source=entry["content"].get("source") if entry["kind"]=="chart" and fmt in ("svg","png") else None
    related=[studio.get_entry(db,source["file_id"])] if source else []
    manifest=digest([entry,sorted((d["id"],d["revision"],resource(db,d).ancestors) for d in deps)])
    return entry,related,manifest


def trash_group(db, entry):
    rows=db.execute("SELECT id FROM studio_entries WHERE deletion_group=? AND deleted_at IS NOT NULL ORDER BY id",(entry["id"],)).fetchall()
    return [studio.get_entry(db,row[0],trash=True) for row in rows]


def trash_context(db,entry,items):
    parent=studio.get_entry(db,entry["parent_id"],trash=True) if entry["parent_id"] else None
    return digest([entry["id"],[(x["id"],x["revision"],resource(db,x).ancestors) for x in items],
                   [parent["id"],parent["revision"],parent["deleted_at"]] if parent else None])


def trash_visible(db,grant):
    result=[]
    for entry in studio.list_entries(db,trash=True):
        scope=resource(db,entry)
        if not granted(db,grant,"studio.trash.list",(scope,)) or not granted(db,grant,group(entry)+".read",(scope,)):
            continue
        items=trash_group(db,entry)
        if not items:
            continue
        if any(not granted(db,grant,"studio.trash.list",(resource(db,x),)) or
               not granted(db,grant,group(x)+".read",(resource(db,x),)) for x in items):
            continue
        result.append({k:entry[k] for k in ("id","name","kind","revision","deleted_at")} |
                      {"mcp_context":trash_context(db,entry,items)})
    return {"items":result}


def plan_restore(db,grant,change):
    if not change.target_id or change.payload:
        raise HTTPException(422,"Restore requires a trash root and empty payload")
    entry=studio.get_entry(db,change.target_id,trash=True)
    items=trash_group(db,entry)
    if not items or not entry["deleted_at"]:
        raise HTTPException(404,"Trash root unavailable")
    claims=[]
    affected=[]
    ids={item["id"] for item in items}
    for item in items:
        scope=resource(db,item)
        if not granted(db,grant,"studio.trash.list",(scope,)) or not granted(db,grant,group(item)+".read",(scope,)):
            raise HTTPException(404,"Trash root unavailable")
        claims.append((group(item)+".restore",(scope,)))
        for dep in refs(item):
            if dep not in ids:
                target=studio.get_entry(db,dep)
                if not readable(db,grant,target):
                    raise HTTPException(403,"Referenced file unavailable")
        affected.append({k:item[k] for k in ("id","name","kind","revision")})
    if entry["parent_id"]:
        parent=studio.get_entry(db,entry["parent_id"])
        if not readable(db,grant,parent):
            raise HTTPException(404,"Restore destination unavailable")
        claims.append((group(entry)+".restore",(resource(db,parent),)))
    if entry["revision"]!=change.expected_revision or trash_context(db,entry,items)!=change.expected_context:
        raise HTTPException(409,"Trash context changed")
    return group(entry)+".restore",(resource(db,entry),),({},entry,claims,affected)


def attachment_list(db,grant,entry_id):
    entry=studio.get_entry(db,entry_id)
    if not readable(db,grant,entry) or not granted(db,grant,"studio.attachment.list",(resource(db,entry),)):
        raise HTTPException(404,"Attachments unavailable")
    return {"items":[dict(row) for row in db.execute(
        "SELECT id,name,content_type,size,sha256,created_at FROM studio_attachments WHERE entry_id=? ORDER BY created_at,id",(entry_id,))]}


def attachment_read(db,grant,entry_id,attachment_id):
    entry=studio.get_entry(db,entry_id)
    if not readable(db,grant,entry) or not granted(db,grant,"studio.attachment.read",(resource(db,entry),)):
        raise HTTPException(404,"Attachment unavailable")
    row=db.execute("SELECT name,content_type,data FROM studio_attachments WHERE id=? AND entry_id=?",(attachment_id,entry_id)).fetchone()
    if row is None:
        raise HTTPException(404,"Attachment unavailable")
    return row["data"],row["content_type"],row["name"]


def backup_prepare(db,grant,folder_id,*,allow_approval=False):
    from app.studio_formats import make_backup
    folder=studio.get_entry(db,folder_id)
    if folder["kind"]!="folder":
        raise HTTPException(404,"Backup folder unavailable")
    claims=[]
    def check(cap,entry):
        target=resource(db,entry)
        mode=policy.decision(db,*grant,cap,(target,))
        if mode=="deny" or (mode=="approval" and not allow_approval):
            raise HTTPException(403,"Every backup entry and attachment must be authorized")
        claims.append((cap,target))
    check("studio.directory.read",folder)
    entries=[folder,*descendants(db,folder)]
    ids={entry["id"] for entry in entries}
    for entry in entries:
        check(group(entry)+".read",entry)
        check("studio.backup.export",entry)
        if entry["kind"]!="folder":
            check("studio.file.export",entry)
        if not refs(entry)<=ids:
            raise HTTPException(409,"Backup has references outside the selected folder")
        if db.execute("SELECT 1 FROM studio_attachments WHERE entry_id=? LIMIT 1",(entry["id"],)).fetchone():
            check("studio.attachment.read",entry)
        if entry["project_id"] is not None and not granted(db,grant,"project.read",(policy.Resource("project:"+str(entry["project_id"]),"human"),)):
            entry["project_id"]=None
    folder["parent_id"]=None
    raw=make_backup(db,selected_entries=entries)
    if len(raw)>4_000_000:
        raise HTTPException(413,"Backup exceeds MCP download budget")
    return raw,claims,[{"id":e["id"],"name":e["name"],"revision":e["revision"]} for e in entries]


def backup_export(db,grant,folder_id):
    return backup_prepare(db,grant,folder_id)[0]


def plan_backup_import(db,grant,change):
    import json
    from app.studio_formats import checked_zip, MANIFEST
    p=change.payload
    if set(p)!={"name","data_base64"} or not isinstance(p["name"],str) or not isinstance(p["data_base64"],str):
        raise HTTPException(422,"Backup name and base64 required")
    if len(p["data_base64"])>1_400_000:
        raise HTTPException(413,"Backup exceeds MCP input budget")
    try:
        raw=base64.b64decode(p["data_base64"],validate=True)
    except (ValueError,binascii.Error):
        raise HTTPException(422,"Invalid base64 backup") from None
    if len(raw)>1_000_000:
        raise HTTPException(413,"Backup exceeds MCP input budget")
    parent=studio.get_entry(db,change.target_id) if change.target_id else None
    if parent and (parent["kind"]!="folder" or not readable(db,grant,parent)):
        raise HTTPException(404,"Backup destination unavailable")
    if change.expected_revision!=(parent["revision"] if parent else 0) or change.expected_context!=(context(db,parent) if parent else digest(["studio:root"])):
        raise HTTPException(409,"Backup destination changed")
    target=resource(db,parent) if parent else root()
    with checked_zip(raw) as archive:
        try:
            manifest=json.loads(archive.read(MANIFEST))
        except (KeyError,ValueError,RuntimeError,RecursionError):
            raise HTTPException(422,"Invalid backup manifest") from None
    if not isinstance(manifest,dict) or manifest.get("format")!="daylight-studio-v1":
        raise HTTPException(422,"Invalid backup format")
    entries=manifest.get("entries")
    attachments=manifest.get("attachments",[])
    if not isinstance(entries,list) or len(entries)>1000 or not isinstance(attachments,list) or len(attachments)>1500:
        raise HTTPException(422,"Invalid backup entries")
    ids=set()
    for item in entries:
        if not isinstance(item,dict) or not isinstance(item.get("id"),str) or item["id"] in ids or item.get("kind") not in studio.KINDS:
            raise HTTPException(422,"Invalid backup entry")
        ids.add(item["id"])
    claims=[("studio.directory.create",(target,))]
    if any(item["kind"]!="folder" for item in entries):
        claims.append(("studio.file.create",(target,)))
    if attachments:
        claims.append(("studio.attachment.create",(target,)))
    for item in entries:
        refs_=item.get("references",[])
        if not isinstance(refs_,list) or any(not isinstance(ref,str) or ref not in ids for ref in refs_):
            raise HTTPException(422,"Backup references must stay within the archive")
    affected=[{"entries":len(entries),"attachments":len(attachments),"bytes":len(raw),
               "sha256":hashlib.sha256(raw).hexdigest()}]
    return "studio.backup.import",(target,),({"raw":raw,"name":studio.name_value(p["name"])},parent,claims,affected)
