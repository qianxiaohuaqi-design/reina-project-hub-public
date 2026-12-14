import csv
import hashlib
import io
import json
import re
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED

import bleach
import markdown
from defusedxml.ElementTree import fromstring
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import ERROR_CODES
from openpyxl.styles import Font, PatternFill

from app.storage import utcnow
from app.studio import KINDS, check_workspace_budget, create_entry, get_entry, list_entries, name_value, reject, update_entry


MAX_UPLOAD = 16 * 1024 * 1024
MAX_EXPANDED = 36 * 1024 * 1024
MANIFEST = "daylight-studio-manifest.json"


def image_type(raw):
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    reject("附件仅接受 PNG、JPEG 或 GIF")


def checked_zip(payload):
    try:
        archive = ZipFile(io.BytesIO(payload))
        members = archive.infolist()
        names = set()
        if len(members) > 3000 or sum(member.file_size for member in members) > MAX_EXPANDED:
            reject("压缩包解压预算超限", 413)
        for member in members:
            name = member.filename
            if (not name or name.startswith("/") or "\\" in name or ":" in name
                or ".." in name.split("/") or name in names or member.flag_bits & 1
                or (member.external_attr >> 16) & 0o170000 == 0o120000):
                reject("压缩包包含危险或重复路径")
            names.add(name)
        return archive
    except BadZipFile:
        reject("不是有效的压缩包")


def text_bytes(value):
    return value.encode("utf-8")


def cell_csv(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def table_cells(sheet):
    return [(tuple(map(int, key.split(","))), value) for key, value in sheet["cells"].items() if value is not None]


def export_entry(entry, fmt):
    kind, content = entry["kind"], entry["content"]
    if fmt in ("json", "source"):
        return text_bytes(json.dumps({"kind": kind, "name": entry["name"], "content": content}, ensure_ascii=False)), "application/json", "json"
    if kind in ("note", "idea") and fmt == "md":
        return text_bytes(content), "text/markdown; charset=utf-8", "md"
    if kind in ("note", "idea") and fmt == "html":
        rendered = markdown.markdown(content, extensions=["tables", "fenced_code"])
        safe = bleach.clean(rendered, tags=["p", "h1", "h2", "h3", "h4", "h5", "h6", "em", "strong", "s",
                            "pre", "code", "blockquote", "ol", "ul", "li", "hr", "br", "table", "th", "td", "tr", "thead", "tbody"],
                            attributes={}, strip=True)
        return text_bytes("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>Daylight Studio</title>" + safe + "</html>"), "text/html; charset=utf-8", "html"
    if kind == "sheet" and fmt == "csv":
        entries = table_cells(content["sheets"][0])
        if not entries:
            return b"", "text/csv; charset=utf-8", "csv"
        limits = [max(position[index] for position, _ in entries) + 1 for index in (0, 1)]
        if limits[0] * limits[1] > 250000:
            reject("稀疏区域太大，建议导出 XLSX", 413)
        cells = dict(entries)
        string = io.StringIO(newline="")
        writer = csv.writer(string)
        writer.writerows([[cell_csv(cells.get((row, col))) for col in range(limits[1])] for row in range(limits[0])])
        return string.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", "csv"
    if kind == "sheet" and fmt == "xlsx":
        workbook = Workbook()
        workbook.remove(workbook.active)
        for sheet in content["sheets"]:
            ws = workbook.create_sheet(sheet["name"])
            types = sheet.get("cell_types", {})
            for (row, col), value in table_cells(sheet):
                cell = ws.cell(row + 1, col + 1, value)
                studio_type = types.get(f"{row},{col}")
                if studio_type:
                    cell.data_type = "s" if studio_type == "text" else "e"
            for key, style in sheet.get("cell_styles", {}).items():
                row, col = map(int,key.split(","))
                cell = ws.cell(row+1,col+1)
                cell.font = Font(bold=style.get("bold",False), **({"color":"FF"+style["color"][1:]} if style.get("color") else {}))
                if style.get("fill"):
                    cell.fill = PatternFill("solid", fgColor="FF"+style["fill"][1:])
        output = io.BytesIO()
        workbook.save(output)
        return output.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"
    if kind in ("mind", "flow") and fmt == "md":
        return text_bytes(mind_markdown(content)), "text/markdown; charset=utf-8", "md"
    reject("此编辑器不支持该导出格式")


def parse_import(kind, payload):
    try:
        if kind in ("note", "idea", "md"):
            return {"kind": "idea" if kind == "idea" else "note", "content": payload.decode("utf-8-sig")}
        if kind == "csv":
            cells = {}
            for row, line in enumerate(csv.reader(io.StringIO(payload.decode("utf-8-sig"), newline=""))):
                if row >= 10000 or len(line) > 1000:
                    reject("CSV 行列数超出预算", 413)
                for col, raw in enumerate(line):
                    if raw:
                        if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", raw):
                            if len(raw) > 25:
                                cells[f"{row},{col}"] = raw
                            else:
                                cells[f"{row},{col}"] = float(raw) if "." in raw else int(raw)
                        else:
                            cells[f"{row},{col}"] = "'" + raw if raw.startswith(("=", "+", "-", "@")) else raw
            return {"kind": "sheet", "content": {"sheets": [{"id": str(uuid4()), "name": "工作表1", "cells": cells}]}}
        if kind == "xlsx":
            with checked_zip(payload) as archive:
                for name in archive.namelist():
                    lower = name.lower()
                    if any(fragment in lower for fragment in ("vbaproject", "externallinks", "embeddings/", "activex/")):
                        reject("不支持含宏、OLE 或外部链接的工作簿")
                    if lower.endswith(".rels"):
                        root = fromstring(archive.read(name))
                        if any(rel.get("TargetMode", "").lower() == "external" for rel in root):
                            reject("不支持外部工作簿资源")
            workbook = load_workbook(io.BytesIO(payload), read_only=True, data_only=False, keep_links=False)
            try:
                sheets = []
                for ws in workbook.worksheets:
                    if len(sheets) >= 20 or not ws.max_row or not ws.max_column or ws.max_row > 10000 or ws.max_column > 1000 or ws.max_row * ws.max_column > 250000:
                        reject("XLSX 工作表尺寸超出预算", 413)
                    cells = {}
                    types = {}
                    styles = {}
                    def rgb(color):
                        if color is not None and color.type == "rgb" and isinstance(color.rgb, str) and re.fullmatch(r"[0-9A-Fa-f]{8}", color.rgb):
                            return "#" + color.rgb[-6:].upper()
                        return None
                    for row, values in enumerate(ws.iter_rows()):
                        if row >= 10000 or len(values) > 1000:
                            reject("XLSX 行列数超出预算", 413)
                        for col, cell in enumerate(values):
                            value = cell.value
                            key = f"{row},{col}"
                            if getattr(cell, "has_style", False):
                                style = {}
                                if cell.font.bold:
                                    style["bold"] = True
                                if (color := rgb(cell.font.color)):
                                    style["color"] = color
                                if cell.fill.patternType == "solid" and (fill := rgb(cell.fill.fgColor)):
                                    style["fill"] = fill
                                if style:
                                    styles[key] = style
                            if value is None:
                                continue
                            if cell.data_type == "f" and not isinstance(value, str):
                                reject("不支持导入数组公式或模拟运算表")
                            key = f"{row},{col}"
                            if cell.data_type == "e":
                                types[key] = "error"
                            elif cell.data_type != "f" and isinstance(value, str) and (value.startswith("=") or value in ERROR_CODES):
                                types[key] = "text"
                            cells[key] = value if isinstance(value, (str, int, float, bool)) else str(value)
                    sheets.append({"id": str(uuid4()), "name": ws.title, "cells": cells, **({"cell_types": types} if types else {}), **({"cell_styles": styles} if styles else {})})
                return {"kind": "sheet", "content": {"sheets": sheets}}
            finally:
                workbook.close()
        if kind in KINDS or kind == "json":
            raw = json.loads(payload)
            if kind == "json":
                if not isinstance(raw, dict) or raw.get("kind") not in KINDS - {"folder"} or "content" not in raw:
                    reject("不是可编辑的 Studio 源文件")
                return {"kind": raw["kind"], "content": raw["content"]}
            return {"kind": kind, "content": raw}
    except (ValueError, KeyError, TypeError, OSError, SyntaxError, RecursionError, csv.Error, BadZipFile):
        reject("文件内容无效或不支持")
    reject("不支持该导入格式")


def make_backup(db, *, selected_entries=None, include_attachments=True):
    # A scoped caller must provide a complete, authorized selection.
    # The human-only whole-workspace backup retains its existing behavior.
    import copy
    entries = list_entries(db) if selected_entries is None else copy.deepcopy(selected_entries)
    live_ids = {entry["id"] for entry in entries}
    for entry in entries:
        if entry["kind"] == "chart" and (source := entry["content"].get("source")):
            if source["file_id"] not in live_ids:
                reject("请先恢复关联工作表，或解除图表关联后再备份", 409)
            entry["content"]["rows"] = []
    files = []
    if include_attachments:
        for entry_id in sorted(live_ids):
            files.extend(dict(row) for row in db.execute(
                "SELECT id,entry_id,name,content_type,size,sha256,data FROM studio_attachments WHERE entry_id=? ORDER BY id",
                (entry_id,)))
    attachment_bytes = {item["id"]: item.pop("data") for item in files}
    payload = text_bytes(json.dumps({"format": "daylight-studio-v1", "entries": entries, "attachments": files}, ensure_ascii=False))
    if len(payload) + sum(map(len, attachment_bytes.values())) > MAX_EXPANDED:
        reject("备份超过预算", 413)
    output = io.BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as zip_file:
        # Deterministic archive bytes allow exact-content approval and revalidation.
        def put(name, data):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            zip_file.writestr(info, data)
        put(MANIFEST, payload)
        for uid, raw in sorted(attachment_bytes.items()):
            put("attachments/" + uid, raw)
    if output.tell() > MAX_UPLOAD:
        reject("备份超过上传预算", 413)
    return output.getvalue()


def restore_backup(db, payload, name, parent_id, *, actor="human"):
    with checked_zip(payload) as archive:
        if MANIFEST not in archive.namelist():
            reject("此压缩包不是 Studio 备份")
        try:
            backup = json.loads(archive.read(MANIFEST))
        except (ValueError, BadZipFile, RuntimeError, RecursionError):
            reject("备份清单损坏")
        if not isinstance(backup, dict) or backup.get("format") != "daylight-studio-v1" or not isinstance(backup.get("entries"), list):
            reject("不支持此备份格式")
        attachments = backup.get("attachments", [])
        if not isinstance(attachments, list) or len(attachments) > 1500:
            reject("附件清单无效")
        decoded, names = [], {MANIFEST}
        for item in attachments:
            uid = item.get("id") if isinstance(item, dict) else None
            if not isinstance(uid, str) or not re.fullmatch(r"[a-f0-9-]{36}", uid):
                reject("附件 ID 无效")
            path = "attachments/" + uid
            if path in names or path not in archive.namelist():
                reject("附件文件缺失或重复")
            names.add(path)
            if archive.getinfo(path).file_size > 2 * 1024 * 1024:
                reject("附件超过容量限制", 413)
            raw = archive.read(path)
            checksum = hashlib.sha256(raw).hexdigest()
            media = image_type(raw)
            if checksum != item.get("sha256") or media != item.get("content_type") or len(raw) != item.get("size"):
                reject("附件校验失败")
            decoded.append((item, raw))
        if names != set(archive.namelist()):
            reject("备份包含未知文件")
    entries = backup["entries"]
    if len(entries) > 1000:
        reject("每次最多恢复 1000 个条目", 413)
    original = {}
    for item in entries:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in original or item.get("kind") not in KINDS:
            reject("备份条目无效或 ID 重复")
        pid = item.get("parent_id")
        refs = item.get("references", [])
        if (pid is not None and not isinstance(pid, str)) or not isinstance(refs, list) or any(not isinstance(ref, str) for ref in refs):
            reject("备份关系无效")
        original[item["id"]] = item
    def remap_diagram(content, ids):
        import copy
        value = copy.deepcopy(content)
        if not isinstance(value, dict) or not isinstance(value.get("nodes"), list):
            return value
        for node in value["nodes"]:
            if isinstance(node, dict) and isinstance(node.get("data"), dict):
                data = node["data"]
                ref = data.pop("file_id", None)
                if isinstance(ref, str) and ref in ids:
                    data["file_id"] = ids[ref]
        return value

    wrapper = create_entry(db, {"kind": "folder", "name": name, "parent_id": parent_id}, actor=actor)
    mapping = {}
    outstanding = dict(original)
    while outstanding:
        count = len(outstanding)
        for old_id, item in tuple(outstanding.items()):
            old_parent = item.get("parent_id")
            if old_parent is not None and old_parent not in mapping:
                continue
            content = item.get("content")
            if item["kind"] in ("mind", "flow"):
                content = remap_diagram(content, {})
            if item["kind"] == "chart" and isinstance(content, dict):
                content = {key: value for key, value in content.items() if key != "source"}
            restored = create_entry(db, {"kind": item["kind"], "parent_id": mapping[old_parent]["id"] if old_parent else wrapper["id"],
                                         "name": item.get("name"), "content": content}, actor=actor)
            mapping[old_id] = restored
            del outstanding[old_id]
        if count == len(outstanding):
            reject("备份目录有循环或父目录缺失")
    for old_id, item in original.items():
        stored = get_entry(db, mapping[old_id]["id"])
        refs = [mapping[ref]["id"] for ref in item.get("references", []) if ref in mapping]
        changes = {"expected_revision": stored["revision"], "references": refs, "favorite": item.get("favorite") is True}
        content = item.get("content")
        if item["kind"] in ("mind", "flow"):
            changes["content"] = remap_diagram(content, {ref: mapping[ref]["id"] for ref in item.get("references", []) if ref in mapping})
        if item["kind"] == "chart" and isinstance(content, dict) and isinstance(content.get("source"), dict):
            old_source = content["source"].get("file_id")
            if isinstance(old_source, str) and old_source in mapping:
                changes["content"] = {**content, "rows": [], "source": {**content["source"], "file_id": mapping[old_source]["id"]}}
            else:
                reject("备份缺少图表的关联工作表")
        update_entry(db, stored["id"], changes, actor=actor)
    totals = {}
    for item, raw in decoded:
        old_entry_id = item.get("entry_id")
        if not isinstance(old_entry_id, str) or old_entry_id not in mapping or mapping[old_entry_id]["kind"] == "folder":
            reject("附件关联不存在")
        size = len(raw)
        totals[old_entry_id] = totals.get(old_entry_id, 0) + size
        if totals[old_entry_id] > 8 * 1024 * 1024:
            reject("附件超出文件预算", 413)
        check_workspace_budget(db, size)
        db.execute("INSERT INTO studio_attachments VALUES (?,?,?,?,?,?,?,?)",
                   (str(uuid4()), mapping[old_entry_id]["id"], name_value(item.get("name")), item["content_type"],
                    size, item["sha256"], raw, utcnow()))
    return get_entry(db, wrapper["id"])


def mind_markdown(content):
    nodes = {node["id"]: node for node in content["nodes"]}
    incoming = {edge["target"] for edge in content["edges"]}
    by_source = {}
    for edge in content["edges"]:
        by_source.setdefault(edge["source"], []).append(edge["target"])
    result, seen = [], set()
    cross_links = False
    def write(uid, depth):
        nonlocal cross_links
        if uid in seen or depth > 30:
            cross_links = True
            return
        seen.add(uid)
        node = nodes[uid]
        data = node.get("data")
        label = str(data.get("label", "") if isinstance(data, dict) else node.get("text", "")).replace("\n", " ")
        result.append("  " * depth + "- " + label)
        for child in by_source.get(uid, ()):
            write(child, depth + 1)
    for uid in [*sorted(set(nodes) - incoming), *nodes]:
        if uid not in seen:
            write(uid, 0)
    # Tree outlines alone cannot represent shared children, cycles or labeled edges.
    parents = {}
    for edge in content["edges"]:
        parents[edge["target"]] = parents.get(edge["target"], 0) + 1
    if content["edges"] and (cross_links or any(n > 1 for n in parents.values()) or len(content["edges"]) >= len(nodes) or any(edge.get("label") for edge in content["edges"])):
        result.extend(["", "## 节点关系", ""])
        for edge in content["edges"]:
            def title(uid):
                node = nodes[uid]
                data = node.get("data") or {}
                return str(data.get("label", node.get("text", uid))).replace("\n", " ")
            label = str(edge.get("label") or "").replace("\n", " ")
            result.append("- " + title(edge["source"]) + " → " + title(edge["target"]) + (f"（{label}）" if label else ""))
    return "\n".join(result)


def convert_content(db, entry, target_kind):
    kind, content = entry["kind"], entry["content"]
    if kind in ("note", "idea") and target_kind == "mind":
        nodes, edges, stack = [], [], []
        for line in content.splitlines():
            match = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
            depth = len(match[1]) - 1 if match else min(8, (len(line) - len(line.lstrip())) // 2 + 1)
            label = match[2] if match else line.strip().lstrip("-* ")
            if not label or len(nodes) >= 300:
                continue
            uid = str(uuid4())
            nodes.append({"id": uid, "position": {"x": depth * 190, "y": len(nodes) * 58}, "data": {"label": label}})
            while stack and stack[-1][0] >= depth:
                stack.pop()
            if stack:
                edges.append({"id": str(uuid4()), "source": stack[-1][1], "target": uid})
            stack.append((depth, uid))
        return {"nodes": nodes, "edges": edges}
    if kind in ("mind", "flow") and target_kind == "note":
        return mind_markdown(content)
    if kind == "sheet" and target_kind == "chart":
        return {"type": "bar", "title": entry["name"], "rows": [],
                "source": {"file_id": entry["id"], "sheet_id": content["sheets"][0]["id"]}}
    reject("不支持这组格式转换")
