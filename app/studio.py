import json
import re
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException
from openpyxl.cell.cell import ERROR_CODES
from pydantic import BaseModel, ConfigDict, Field

from app.storage import utcnow


KINDS = {"folder", "note", "idea", "sheet", "mind", "flow", "board", "gantt", "chart"}
MAX_BYTES = 1_000_000
MAX_ENTRIES = 1000
MAX_WORKSPACE_BYTES = 30 * 1024 * 1024
KEEP_VERSIONS = 20
MAX_SQLITE_INT = 2**63 - 1
ProjectId = Annotated[int, Field(ge=1, le=MAX_SQLITE_INT)]


def init_studio(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS studio_entries (
            id TEXT PRIMARY KEY,
            parent_id TEXT REFERENCES studio_entries(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            content_json TEXT NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1,
            revision INTEGER NOT NULL DEFAULT 1,
            favorite INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT,
            deletion_group TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS studio_live_names
            ON studio_entries(COALESCE(parent_id, ''),name COLLATE NOCASE) WHERE deleted_at IS NULL;
        CREATE TABLE IF NOT EXISTS studio_references (
            source_id TEXT NOT NULL REFERENCES studio_entries(id),
            target_id TEXT NOT NULL REFERENCES studio_entries(id),
            PRIMARY KEY(source_id,target_id)
        );
        CREATE TABLE IF NOT EXISTS studio_versions (
            entry_id TEXT NOT NULL REFERENCES studio_entries(id),
            revision INTEGER NOT NULL,
            snapshot_json TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(entry_id,revision)
        );
        CREATE TABLE IF NOT EXISTS studio_attachments (
            id TEXT PRIMARY KEY,
            entry_id TEXT NOT NULL REFERENCES studio_entries(id),
            name TEXT NOT NULL,
            content_type TEXT NOT NULL,
            size INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            data BLOB NOT NULL,
            created_at TEXT NOT NULL
        );
    """)


class StudioModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateEntry(StudioModel):
    name: str = Field(min_length=1, max_length=140)
    kind: str
    parent_id: str | None = None
    project_id: ProjectId | None = None
    content: object = None
    references: list[str] = Field(default_factory=list, max_length=100)


class Revision(StudioModel):
    expected_revision: int = Field(ge=1, le=MAX_SQLITE_INT)


class UpdateEntry(Revision):
    name: str | None = Field(default=None, max_length=140)
    parent_id: str | None = None
    project_id: ProjectId | None = None
    favorite: bool = False
    content: object = None
    references: list[str] = Field(default_factory=list, max_length=100)


class ConvertEntry(Revision):
    kind: str
    name: str = Field(min_length=1, max_length=140)


def reject(message, status=422):
    raise HTTPException(status, message)


def json_data(value):
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        size = len(encoded.encode())
    except (RecursionError, ValueError, TypeError):
        reject("无效的文档数据")
    if size > MAX_BYTES:
        reject("文档超过 1 MB", 413)
    return encoded


def blank(kind):
    if kind == "sheet":
        return {"sheets": [{"id": str(uuid4()), "name": "工作表1", "cells": {}}]}
    return {
        "folder": None, "note": "", "idea": "", "mind": {"nodes": [], "edges": []},
        "flow": {"nodes": [], "edges": []}, "board": {"elements": []}, "gantt": {"tasks": []},
        "chart": {"type": "bar", "title": "", "rows": []},
    }[kind]


def check_workspace_budget(db, new_bytes, before_bytes=0):
    total = db.execute("SELECT COALESCE(SUM(length(CAST(content_json AS BLOB))),0) FROM studio_entries").fetchone()[0]
    attachments = db.execute("SELECT COALESCE(SUM(size),0) FROM studio_attachments").fetchone()[0]
    if total + attachments + new_bytes - before_bytes > MAX_WORKSPACE_BYTES:
        reject("工作室已达 30 MB 数据预算", 413)


def validate_content(kind, content):
    json_data(content)
    if kind == "folder":
        if content is not None:
            reject("文件夹不能包含编辑内容")
        return
    if kind in ("note", "idea"):
        if not isinstance(content, str):
            reject("Markdown 内容必须是字符串")
        return
    if not isinstance(content, dict):
        reject("编辑器内容必须是对象")
    if kind == "sheet":
        sheets = content.get("sheets")
        if not isinstance(sheets, list) or not 1 <= len(sheets) <= 20:
            reject("工作簿必须包含 1–20 个工作表")
        ids, names = set(), set()
        for sheet in sheets:
            if not isinstance(sheet, dict):
                reject("无效工作表")
            sid, name, cells = sheet.get("id"), sheet.get("name"), sheet.get("cells")
            types = sheet.get("cell_types", {})
            if not isinstance(sid, str) or not sid or len(sid) > 100 or sid in ids:
                reject("无效或重复的工作表 ID")
            if not isinstance(name, str) or not name.strip() or len(name) > 31 or any(char in name for char in r"\/:?*[]") or name.casefold() in names:
                reject("无效或重复的工作表名称")
            if not isinstance(cells, dict) or len(cells) > 20000:
                reject("工作表超过单元格预算")
            if not isinstance(types, dict) or len(types) > len(cells) or not types.keys() <= cells.keys():
                reject("无效的 XLSX 单元格类型")
            styles = sheet.get("cell_styles", {})
            if not isinstance(styles, dict) or len(styles)>20000:
                reject("无效的单元格格式")
            for key, style in styles.items():
                if not re.fullmatch(r"(?:0|[1-9][0-9]{0,3}),(?:0|[1-9][0-9]{0,2})",key) or not isinstance(style,dict) or set(style)-{"bold","color","fill"}:
                    reject("无效的单元格格式")
                if "bold" in style and type(style["bold"]) is not bool:
                    reject("无效的粗体格式")
                if any(not isinstance(style[k],str) or not re.fullmatch(r"#[0-9a-fA-F]{6}",style[k]) for k in ("color","fill") if k in style):
                    reject("无效的单元格颜色")
            for key, value in cells.items():
                if not re.fullmatch(r"(?:0|[1-9][0-9]{0,3}),(?:0|[1-9][0-9]{0,2})", key):
                    reject("单元格坐标超出预算")
                if value is not None and not isinstance(value, (str, int, float, bool)):
                    reject("无效单元格值")
                if isinstance(value, str) and len(value) > 32767:
                    reject("单元格文本超出 XLSX 长度限制")
                if key in types:
                    valid_text = types[key] == "text" and isinstance(value, str) and (value.startswith("=") or value in ERROR_CODES)
                    valid_error = types[key] == "error" and isinstance(value, str) and re.fullmatch(r"#[A-Z0-9_/.]{1,25}[!?]?", value)
                    if not (valid_text or valid_error):
                        reject("无效的 XLSX 单元格类型")
                elif isinstance(value, str) and value.startswith("="):
                    # Operators inside Excel's quoted string literals are plain text.
                    expression = re.sub(r'"(?:[^"]|"")*"', '""', value)
                    if re.search(r"(?i)(WEBSERVICE|HYPERLINK|IMPORT[A-Z]+|IMAGE|RTD)\s*\(|\[[^]]+\]|[|]", expression):
                        reject("不允许外部链接或外部数据公式")
            ids.add(sid)
            names.add(name.casefold())
    elif kind in ("mind", "flow"):
        nodes, edges = content.get("nodes"), content.get("edges")
        if not isinstance(nodes, list) or not isinstance(edges, list) or len(nodes) > 600 or len(edges) > 1200:
            reject("图形内容无效或超出预算")
        ids = [node.get("id") for node in nodes if isinstance(node, dict)]
        if len(ids) != len(nodes) or any(not isinstance(uid, str) or not uid for uid in ids) or len(set(ids)) != len(ids):
            reject("无效或重复的节点")
        ids = set(ids)
        if any(not isinstance(edge, dict) or not isinstance(edge.get("source"), str) or not isinstance(edge.get("target"), str)
               or edge["source"] not in ids or edge["target"] not in ids for edge in edges):
            reject("连线必须指向现有节点")
    elif kind == "board":
        elements = content.get("elements")
        if not isinstance(elements, list) or len(elements) > 1000 or any(not isinstance(el, dict) for el in elements):
            reject("白板内容无效或超出预算")
        if content.get("files") or any(el.get("type") in ("iframe", "embeddable", "image") for el in elements):
            reject("首版白板不接收外部嵌入与图片元素")
    elif kind == "gantt":
        from datetime import date
        tasks = content.get("tasks")
        if not isinstance(tasks, list) or len(tasks) > 300 or any(not isinstance(task, dict) for task in tasks):
            reject("无效的甘特任务")
        graph = {}
        for task in tasks:
            uid, title, progress = task.get("id"), task.get("name"), task.get("progress", 0)
            if not isinstance(uid, str) or not uid or uid in graph or not isinstance(title, str) or not title.strip() or type(progress) not in (int, float) or not 0 <= progress <= 100:
                reject("任务 ID、名称或完成度无效")
            try:
                start, end = date.fromisoformat(task["start"]), date.fromisoformat(task["end"])
                if end < start or (end - start).days > 3650 or not 1970 <= start.year <= 2100 or not 1970 <= end.year <= 2100:
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                reject("无效的任务日期范围")
            deps = task.get("dependencies", [])
            if isinstance(deps, str):
                deps = deps.split(",") if deps else []
            if not isinstance(deps, list) or any(not isinstance(dep, str) for dep in deps):
                reject("无效的任务依赖")
            graph[uid] = deps
        visiting, visited = set(), set()
        def visit(uid):
            if uid in visiting or uid not in graph:
                reject("任务依赖循环或不存在")
            if uid not in visited:
                visiting.add(uid)
                for dependency in graph[uid]:
                    visit(dependency)
                visiting.remove(uid)
                visited.add(uid)
        for uid in graph:
            visit(uid)
    else:
        rows = content.get("rows")
        if content.get("type") not in ("bar", "line", "pie", "radar", "area", "scatter", "combo") or not isinstance(rows, list) or len(rows) > 2500:
            reject("无效的图表类型或数据")
        if any(not isinstance(item, list) or not 2 <= len(item) <= 13 or not isinstance(item[0], str)
               or any(type(value) not in (int, float) for value in item[1:]) for item in rows):
            reject("图表数据需要分类与数值")
        names = content.get("series_names", [])
        if not isinstance(names, list) or len(names) > 12 or any(not isinstance(n, str) or len(n) > 100 for n in names):
            reject("无效的图表系列名称")
        settings = content.get("settings", {})
        if not isinstance(settings, dict) or set(settings)-{"xTitle","yTitle","legend","grid","colors","numericX"}:
            reject("无效的图表设置")
        if any(not isinstance(settings[k],str) or len(settings[k])>100 for k in ("xTitle","yTitle") if k in settings) or any(type(settings[k]) is not bool for k in ("legend","grid","numericX") if k in settings):
            reject("无效的图表设置")
        colors=settings.get("colors",[])
        if not isinstance(colors,list) or len(colors)>12 or any(not isinstance(c,str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}",c) for c in colors):
            reject("无效的图表颜色")
        source = content.get("source")
        if source is not None and (not isinstance(source, dict)
                or not isinstance(source.get("file_id"), str) or not isinstance(source.get("sheet_id"), str)):
            reject("无效的图表来源")


def name_value(name):
    if not isinstance(name, str):
        reject("名称无效")
    name = name.strip()
    if not name or len(name) > 140 or name in (".", "..") or any(ord(ch) < 32 or ch in "/\\" for ch in name):
        reject("名称无效")
    return name


def _entry(db, row):
    result = dict(row)
    result["content"] = json.loads(result.pop("content_json"))
    result.pop("deletion_group")
    result["favorite"] = bool(result["favorite"])
    result["references"] = [item[0] for item in db.execute(
        "SELECT target_id FROM studio_references WHERE source_id=? ORDER BY target_id", (result["id"],))]
    return result


def get_entry(db, entry_id, *, trash=False):
    row = db.execute("SELECT * FROM studio_entries WHERE id=?", (entry_id,)).fetchone()
    if row is None or (row["deleted_at"] and not trash):
        reject("文件不存在", 404)
    return _entry(db, row)


def list_entries(db, *, trash=False):
    query = ("SELECT * FROM studio_entries WHERE (deleted_at IS NOT NULL)=? "
             "ORDER BY updated_at DESC, name, id LIMIT ?")
    return [_entry(db, row) for row in db.execute(query, (trash, MAX_ENTRIES))]


def validate_diagram_refs(entry):
    if entry["kind"] not in ("mind", "flow"):
        return
    for node in entry["content"]["nodes"]:
        data = node.get("data")
        if not isinstance(data, dict) or data.get("file_id") is None:
            continue
        ref = data["file_id"]
        if not isinstance(ref, str) or ref not in entry["references"]:
            reject("节点只能引用已关联的文件；移除文件关联前请先解除节点引用")


def _check_metadata(db, entry):
    ancestor = entry["parent_id"]
    depth = 0
    while ancestor is not None:
        depth += 1
        if ancestor == entry["id"] or depth > 32:
            reject("文件夹层级过深或存在循环")
        parent = get_entry(db, ancestor)
        if parent["kind"] != "folder":
            reject("父目录必须是文件夹")
        ancestor = parent["parent_id"]
    project_id = entry["project_id"]
    if project_id is not None and not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
        reject("关联的项目不存在")
    refs = entry["references"]
    if not isinstance(refs, list) or len(refs) > 100 or any(not isinstance(ref, str) for ref in refs):
        reject("引用无效")
    for ref in set(refs):
        if ref == entry["id"] or get_entry(db, ref)["kind"] == "folder":
            reject("只能引用其他文件")
    validate_diagram_refs(entry)
    if entry["kind"] == "chart" and (source := entry["content"].get("source")):
        target = get_entry(db, source["file_id"])
        if target["kind"] != "sheet" or not any(sheet["id"] == source["sheet_id"] for sheet in target["content"]["sheets"]):
            reject("来源工作表不存在")


def _check_name(db, entry):
    if db.execute(
        "SELECT 1 FROM studio_entries WHERE parent_id IS ? AND name=? COLLATE NOCASE AND id<>? AND deleted_at IS NULL",
        (entry["parent_id"], entry["name"], entry["id"]),
    ).fetchone():
        reject("同一目录已存在同名文件", 409)


def _snapshot(db, entry, actor):
    db.execute("INSERT INTO studio_versions VALUES (?,?,?,?,?)",
               (entry["id"], entry["revision"], json.dumps({k: entry[k] for k in ("content", "references", "project_id")}, ensure_ascii=False),
                actor, utcnow()))
    db.execute("DELETE FROM studio_versions WHERE entry_id=? AND revision NOT IN "
               "(SELECT revision FROM studio_versions WHERE entry_id=? ORDER BY revision DESC LIMIT ?)",
               (entry["id"], entry["id"], KEEP_VERSIONS))


def _references(db, entry):
    db.execute("DELETE FROM studio_references WHERE source_id=?", (entry["id"],))
    db.executemany("INSERT INTO studio_references VALUES (?,?)",
                   [(entry["id"], ref) for ref in sorted(set(entry["references"]))])


def create_entry(db, payload, *, actor="human"):
    kind = payload["kind"]
    if kind not in KINDS:
        reject("不支持此文件类型")
    if db.execute("SELECT COUNT(*) FROM studio_entries").fetchone()[0] >= MAX_ENTRIES:
        reject("工作室文件总量已达上限", 413)
    content = payload.get("content")
    if content is None:
        content = blank(kind)
    validate_content(kind, content)
    encoded = json_data(content)
    check_workspace_budget(db, len(encoded.encode()))
    now = utcnow()
    entry = {
        "id": str(uuid4()), "name": name_value(payload["name"]), "kind": kind,
        "parent_id": payload.get("parent_id"), "project_id": payload.get("project_id"),
        "references": payload.get("references", []), "content": content, "revision": 1,
    }
    _check_metadata(db, entry)
    _check_name(db, entry)
    db.execute("INSERT INTO studio_entries (id,name,kind,parent_id,project_id,content_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
               (entry["id"], entry["name"], kind, entry["parent_id"], entry["project_id"], encoded, now, now))
    _references(db, entry)
    _snapshot(db, entry, actor)
    _touch_parent(db, entry["parent_id"], actor)
    return get_entry(db, entry["id"])


def check_revision(entry, expected):
    if entry["revision"] != expected:
        reject("当前版本已变化，请重新加载后重试", 409)


def touch_entry(db, entry, *, actor="human"):
    db.execute("UPDATE studio_entries SET revision=revision+1, updated_at=? WHERE id=?", (utcnow(), entry["id"]))
    touched = get_entry(db, entry["id"])
    _snapshot(db, touched, actor)
    return touched


def _touch_parent(db, parent_id, actor="human"):
    if parent_id is not None:
        touch_entry(db, get_entry(db, parent_id), actor=actor)


def update_entry(db, entry_id, payload, *, actor="human"):
    entry = get_entry(db, entry_id)
    check_revision(entry, payload["expected_revision"])
    changed = {key: val for key, val in payload.items() if key in ("name", "parent_id", "project_id", "favorite", "content", "references")}
    before = dict(entry)
    entry.update(changed)
    entry["name"] = name_value(entry["name"])
    if entry == before:
        return entry
    validate_content(entry["kind"], entry["content"])
    encoded = json_data(entry["content"])
    check_workspace_budget(db, len(encoded.encode()), len(json_data(before["content"]).encode()))
    _check_metadata(db, entry)
    _check_name(db, entry)
    entry["revision"] += 1
    db.execute("UPDATE studio_entries SET name=?,parent_id=?,project_id=?,favorite=?,content_json=?,revision=?,updated_at=? WHERE id=?",
               (entry["name"], entry["parent_id"], entry["project_id"], entry["favorite"], encoded,
                entry["revision"], utcnow(), entry_id))
    _references(db, entry)
    _snapshot(db, entry, actor)
    if before["parent_id"] != entry["parent_id"]:
        _touch_parent(db, before["parent_id"], actor)
    if before["parent_id"] != entry["parent_id"] or before["name"] != entry["name"]:
        _touch_parent(db, entry["parent_id"], actor)
    return get_entry(db, entry_id)


def version_content(db, entry_id, revision):
    if not 1 <= revision <= MAX_SQLITE_INT:
        reject("无效的历史版本号")
    row = db.execute("SELECT snapshot_json FROM studio_versions WHERE entry_id=? AND revision=?", (entry_id, revision)).fetchone()
    if row is None:
        reject("历史版本不存在", 404)
    return json.loads(row[0])


def change_trash(db, entry_id, expected_revision, restore):
    entry = get_entry(db, entry_id, trash=restore)
    check_revision(entry, expected_revision)
    if restore:
        if not entry["deleted_at"]:
            reject("文件不在回收站", 409)
        group = db.execute("SELECT deletion_group FROM studio_entries WHERE id=?", (entry_id,)).fetchone()[0]
        if group != entry_id:
            reject("请先恢复被删除的上级文件夹", 409)
        _check_metadata(db, {**entry, "references": [], "content": blank(entry["kind"])})
        _check_name(db, entry)
        db.execute("UPDATE studio_entries SET deleted_at=NULL,deletion_group=NULL,revision=revision+1,updated_at=? "
                   "WHERE deletion_group=?", (utcnow(), entry_id))
    else:
        now = utcnow()
        db.execute("""WITH RECURSIVE descendants(id) AS (
            SELECT id FROM studio_entries WHERE id=?
            UNION ALL SELECT entry.id FROM studio_entries entry JOIN descendants tree ON tree.id=entry.parent_id
                WHERE entry.deleted_at IS NULL
        ) UPDATE studio_entries SET deleted_at=?,deletion_group=?,revision=revision+1,updated_at=?
        WHERE id IN (SELECT id FROM descendants)""", (entry_id, now, entry_id, now))
    _touch_parent(db, entry["parent_id"])
    return get_entry(db, entry_id, trash=not restore)
