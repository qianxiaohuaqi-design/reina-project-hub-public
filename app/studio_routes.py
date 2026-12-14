import hashlib
from urllib.parse import quote
from uuid import uuid4

from fastapi import Depends, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.storage import connection, utcnow
from app.studio import (ConvertEntry, CreateEntry, Revision, UpdateEntry, change_trash, check_workspace_budget,
                        check_revision, create_entry, get_entry, list_entries, name_value, reject, touch_entry,
                        update_entry, version_content)
from app.studio_formats import MAX_UPLOAD, convert_content, export_entry, image_type, make_backup, parse_import, restore_backup


def attachment(data, media, name):
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


async def upload(request, limit=MAX_UPLOAD):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            reject("上传超过容量限制", 413)
        data.extend(chunk)
    return bytes(data)


def attach_studio(app, require_user):
    auth = Depends(require_user)

    @app.get("/api/studio/entries")
    def entries(trash: bool = False, _=auth):
        with connection() as db:
            return list_entries(db, trash=trash)

    @app.get("/api/studio/search")
    def search(query: str = "", _=auth):
        query = query.strip().casefold()[:200]
        with connection() as db:
            return [entry for entry in list_entries(db) if query in entry["name"].casefold() or
                    (isinstance(entry["content"], str) and query in entry["content"].casefold())][:200]

    @app.get("/api/studio/entries/{entry_id}")
    def entry(entry_id: str, _=auth):
        with connection() as db:
            return get_entry(db, entry_id)

    @app.post("/api/studio/entries", status_code=201)
    def create(payload: CreateEntry, _=auth):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return create_entry(db, payload.model_dump())

    @app.put("/api/studio/entries/{entry_id}")
    def update(entry_id: str, payload: UpdateEntry, _=auth):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return update_entry(db, entry_id, payload.model_dump(exclude_unset=True))

    @app.delete("/api/studio/entries/{entry_id}")
    def trash_entry(entry_id: str, expected_revision: int, _=auth):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return change_trash(db, entry_id, expected_revision, False)

    @app.post("/api/studio/entries/{entry_id}/restore")
    def restore_entry(entry_id: str, payload: Revision, _=auth):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return change_trash(db, entry_id, payload.expected_revision, True)

    @app.get("/api/studio/entries/{entry_id}/versions")
    def versions(entry_id: str, _=auth):
        with connection() as db:
            get_entry(db, entry_id)
            return [dict(row) for row in db.execute(
                "SELECT revision,created_at,actor_id FROM studio_versions WHERE entry_id=? ORDER BY revision DESC", (entry_id,))]

    @app.post("/api/studio/entries/{entry_id}/versions/{revision}/restore")
    def restore_version(entry_id: str, revision: int, payload: Revision, _=auth):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            historical = version_content(db, entry_id, revision)
            return update_entry(db, entry_id, {**historical, "expected_revision": payload.expected_revision})

    @app.post("/api/studio/entries/{entry_id}/convert", status_code=201)
    def convert(entry_id: str, payload: ConvertEntry, _=auth):
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            original = get_entry(db, entry_id)
            check_revision(original, payload.expected_revision)
            content = convert_content(db, original, payload.kind)
            return create_entry(db, {"name": payload.name, "kind": payload.kind, "content": content, "references": [entry_id],
                                     "project_id": original["project_id"], "parent_id": original["parent_id"]})

    @app.get("/api/studio/entries/{entry_id}/export")
    def export(entry_id: str, format: str, _=auth):
        with connection() as db:
            original = get_entry(db, entry_id)
            data, media, ext = export_entry(original, format)
            return attachment(data, media, original["name"] + "." + ext)

    @app.get("/api/studio/backup")
    def backup(_=auth):
        with connection() as db:
            db.execute("BEGIN")
            return attachment(make_backup(db), "application/zip", "daylight-studio.zip")

    @app.post("/api/studio/imports", status_code=201)
    async def imports(request: Request, kind: str, name: str, parent_id: str | None = None, _=auth):
        payload = await upload(request)
        def persist():
            imported = parse_import(kind, payload) if kind != "zip" else None
            with connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if imported is None:
                    return restore_backup(db, payload, name, parent_id)
                return create_entry(db, {**imported, "name": name, "parent_id": parent_id})
        return await run_in_threadpool(persist)

    @app.get("/api/studio/entries/{entry_id}/attachments")
    def files(entry_id: str, _=auth):
        with connection() as db:
            get_entry(db, entry_id)
            return [dict(row) for row in db.execute(
                "SELECT id,name,content_type,size,sha256,created_at FROM studio_attachments WHERE entry_id=? ORDER BY created_at", (entry_id,))]

    @app.post("/api/studio/entries/{entry_id}/attachments", status_code=201)
    async def attach(entry_id: str, request: Request, name: str, expected_revision: int, _=auth):
        raw = await upload(request, 2 * 1024 * 1024)
        return await run_in_threadpool(persist_attachment, entry_id, name, expected_revision, raw)

    def persist_attachment(entry_id, name, expected_revision, raw):
        name = name_value(name)
        content_type = image_type(raw)
        uid, digest = str(uuid4()), hashlib.sha256(raw).hexdigest()
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current = get_entry(db, entry_id)
            check_revision(current, expected_revision)
            if current["kind"] == "folder":
                reject("文件夹不能附加图片")
            existing = db.execute("SELECT COALESCE(SUM(size),0) FROM studio_attachments WHERE entry_id=?", (entry_id,)).fetchone()[0]
            if existing + len(raw) > 8 * 1024 * 1024:
                reject("单文件的附件预算是 8 MB", 413)
            check_workspace_budget(db, len(raw))
            db.execute("INSERT INTO studio_attachments VALUES (?,?,?,?,?,?,?,?)",
                       (uid, entry_id, name, content_type, len(raw), digest, raw, utcnow()))
            next_entry = touch_entry(db, current)
        return {"id": uid, "name": name, "content_type": content_type, "size": len(raw),
                "sha256": digest, "revision": next_entry["revision"]}

    @app.get("/api/studio/entries/{entry_id}/attachments/{attachment_id}")
    def download(entry_id: str, attachment_id: str, _=auth):
        with connection() as db:
            get_entry(db, entry_id)
            row = db.execute("SELECT name,content_type,data FROM studio_attachments WHERE id=? AND entry_id=?",
                             (attachment_id, entry_id)).fetchone()
            if row is None:
                reject("附件不存在", 404)
            return attachment(row["data"], row["content_type"], row["name"])


    @app.get("/api/studio/entries/{entry_id}/attachments/{attachment_id}/preview")
    def preview_image(entry_id: str, attachment_id: str, _=auth):
        # Same authenticated file-local lookup as download; never accepts an external URL.
        with connection() as db:
            get_entry(db, entry_id)
            row = db.execute("SELECT content_type,data FROM studio_attachments WHERE id=? AND entry_id=?",
                             (attachment_id, entry_id)).fetchone()
            if row is None:
                reject("附件不存在", 404)
            media = image_type(row["data"])
            if not media or media != row["content_type"]:
                reject("附件不是受支持的图片类型", 422)
            return Response(row["data"], media_type=media, headers={
                "Content-Disposition": "inline",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Cache-Control": "private, no-store",
            })


    @app.get("/api/studio/entries/{entry_id}/project-tasks")
    def project_tasks(entry_id: str, _=auth):
        # Owner-only live view. MCP uses its own separately authorized project/task tools.
        from app.collaboration_projects import version
        with connection() as db:
            entry = get_entry(db, entry_id)
            if entry["kind"] != "gantt":
                reject("仅甘特图支持关联项目任务")
            if entry["project_id"] is None:
                return {"items": []}
            rows = db.execute("SELECT * FROM tasks WHERE project_id=? ORDER BY id LIMIT 500", (entry["project_id"],))
            return {"items": [{k: row[k] for k in ("id","title","plan_date","due_date","status")} |
                              {"mcp_version": version(db,"tasks",dict(row))} for row in rows]}
