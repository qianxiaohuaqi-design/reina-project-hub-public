"""Owner audit queries over event metadata."""

import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path as FilePath
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Path, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.ai_collaboration import CAPABILITIES
from app.collaboration_records import KINDS
from app.engagement import local_zone, validate_day
from app.storage import connection


MAX_ID = 2**63 - 1
# Targets can be access tickets. The list and the detail item share this projection.
AUDIT_FIELDS = "id, actor, action, outcome, created_at"
NO_STORE = {"Cache-Control": "no-store"}
AuditID = Annotated[int, Path(ge=1, le=MAX_ID)]
RESOURCE_UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
STUDIO_ENTRY_ACTIONS = frozenset({
    "studio.create", "studio.import", "studio.update", "studio.rename", "studio.move",
    "studio.delete", "studio.restore", "studio.restore_version", "studio.convert",
    "studio.attachment_delete", "studio.backup_import", "studio.backup.export", "studio.file.export",
})
MEMBER_ACTIONS = frozenset({"member.create", "member.profile", "policy.replace", "binding.create", "binding.revoke"})
# The original task and feature creation writers log their parent project.
NUMERIC_TARGETS = {
    "project": ("projects", {
        "project.create", "project.update", "project.reorder", "project.archive", "project.delete",
        "task.create", "feature.create_draft", "activity.record",
    }),
    "task": ("tasks", {"task.update", "task.complete", "task.reopen", "task.delete"}),
    "milestone": ("milestones", {"milestone.create", "milestone.update", "milestone.complete", "milestone.delete"}),
    "feature": ("features", {"feature.update_draft", "feature.submit_review", "feature.update_status", "feature.delete"}),
}


class AuditFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    member_id: str | None = Field(
        default=None, pattern=rf"^(human|{RESOURCE_UUID})$",
    )
    module: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,31}$")
    action: str | None = Field(default=None, max_length=80, pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
    outcome: Literal["applied", "pending", "approved", "rejected"] | None = None
    start: str | None = Field(default=None, max_length=10)
    end: str | None = Field(default=None, max_length=10)
    page: int = Field(default=1, ge=1, le=MAX_ID)
    limit: int = Field(default=25, ge=1, le=100)
    snapshot: int | None = Field(default=None, ge=0, le=MAX_ID)


def date_bounds(start, end, zone):
    try:
        first = date.fromisoformat(validate_day(start)) if start is not None else None
        last = date.fromisoformat(validate_day(end)) if end is not None else None
        if first is not None and last is not None and first > last:
            raise ValueError("Start date must be on or before end date")
        # Match the UTC ISO format used by storage.utcnow. Convert each midnight
        # independently so short and long days at DST boundaries are included.
        return tuple(
            datetime.combine(day, time.min, zone).astimezone(timezone.utc).isoformat(timespec="seconds")
            if day is not None else None
            for day in (first, last + timedelta(days=1) if last is not None else None)
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except OverflowError as exc:
        raise HTTPException(422, "Date outside supported range") from exc


def list_audit(filters: Annotated[AuditFilters, Query()], response: Response):
    zone = local_zone()
    start, end = date_bounds(filters.start, filters.end, zone)
    response.headers.update(NO_STORE)
    with connection() as db:
        db.execute("BEGIN")
        newest = db.execute("SELECT COALESCE(MAX(id), 0) FROM ai_collab_audit").fetchone()[0]
        snapshot = newest if filters.snapshot is None else min(newest, filters.snapshot)
        conditions = ["id <= ?"]
        params = [snapshot]
        if filters.module is not None:
            conditions.append("action GLOB ?")
            params.append(filters.module + ".*")
        for condition, value in (
            ("actor = ?", filters.member_id), ("action = ?", filters.action),
            ("outcome = ?", filters.outcome), ("created_at >= ?", start), ("created_at < ?", end),
        ):
            if value is not None:
                conditions.append(condition)
                params.append(value)
        where = " AND ".join(conditions)
        total = db.execute(f"SELECT COUNT(*) FROM ai_collab_audit WHERE {where}", params).fetchone()[0]
        offset = (filters.page - 1) * filters.limit
        items = []
        if offset < total:
            items = [dict(row) for row in db.execute(
                f"""SELECT {AUDIT_FIELDS} FROM ai_collab_audit WHERE {where}
                    ORDER BY id DESC LIMIT ? OFFSET ?""",
                [*params, filters.limit, offset],
            )]
        actors = [row[0] for row in db.execute(
            """SELECT 'human' AS actor UNION SELECT id FROM ai_collab_members
               UNION SELECT actor FROM ai_collab_audit WHERE id <= ? ORDER BY actor""", (snapshot,),
        )]
        actions = [row[0] for row in db.execute(
            "SELECT DISTINCT action FROM ai_collab_audit WHERE id <= ? ORDER BY action", (snapshot,),
        )]
    return {
        "items": items, "timezone": str(zone), "page": filters.page, "limit": filters.limit,
        "total": total, "snapshot": snapshot, "actors": actors, "actions": actions,
        "modules": sorted({action.partition(".")[0] for action in actions}),
    }


def studio_audit_context(db, action, target):
    entry = db.execute(
        "SELECT id, kind, name, revision, deleted_at, deletion_group, parent_id FROM studio_entries WHERE id=?",
        (target,),
    ).fetchone()
    if entry is None:
        return None, None
    trashed = entry["deleted_at"] is not None
    resource = {
        "kind": "studio." + entry["kind"], "id": entry["id"], "label": entry["name"],
        "revision": entry["revision"], "state": "trash" if trashed else "present",
    }
    if trashed and action == "studio.delete" and entry["deletion_group"] == target:
        parent = entry["parent_id"]
        parent_available = parent is None or db.execute(
            "SELECT 1 FROM studio_entries WHERE id=? AND kind='folder' AND deleted_at IS NULL", (parent,),
        ).fetchone() is not None
        name_conflict = db.execute(
            "SELECT 1 FROM studio_entries WHERE parent_id IS ? AND name=? COLLATE NOCASE AND deleted_at IS NULL",
            (parent, entry["name"]),
        ).fetchone() is not None
        if parent_available and not name_conflict:
            return resource, {"kind": "studio_trash", "href": "/studio/"}
    if not trashed and entry["kind"] != "folder" and action in ("studio.update", "studio.restore_version"):
        revisions = [row[0] for row in db.execute(
            "SELECT revision FROM studio_versions WHERE entry_id=? AND revision<? ORDER BY revision DESC",
            (target, entry["revision"]),
        )]
        if revisions:
            return resource, {"kind": "studio_history", "href": "/studio/", "revisions": revisions}
    return resource, None


def audit_context(db, action, outcome, target):
    # Approval outcomes and every one-time access event use request or ticket IDs.
    if outcome != "applied" or action.startswith("access."):
        return None, None

    if re.fullmatch(r"[1-9][0-9]{0,18}", target) and int(target) <= MAX_ID:
        for kind, (table, actions) in NUMERIC_TARGETS.items():
            if action in actions:
                columns = "name, status" if action == "project.archive" else "1"
                current = db.execute(f"SELECT {columns} FROM {table} WHERE id=?", (target,)).fetchone()
                if current:
                    if action == "project.archive" and current["status"] == "archived":
                        return (
                            {"kind": kind, "id": target, "state": "archived", "label": current["name"]},
                            {"kind": "project_archive", "href": "/"},
                        )
                    return {"kind": kind, "id": target, "state": "present"}, None
                if db.execute("SELECT 1 FROM ai_collab_project_revisions WHERE kind=? AND entity_id=?",
                              (table, target)).fetchone():
                    return {"kind": kind, "id": target, "state": "removed"}, None

    if not re.fullmatch(RESOURCE_UUID, target) or db.execute(
        "SELECT 1 FROM ai_collab_requests WHERE id=?", (target,),
    ).fetchone():
        return None, None
    if action in STUDIO_ENTRY_ACTIONS:
        return studio_audit_context(db, action, target)
    if action == "studio.attachment.create":
        attachment = db.execute("SELECT id, entry_id FROM studio_attachments WHERE id=?", (target,)).fetchone()
        if attachment:
            return {"kind": "studio.attachment", "id": attachment["id"], "entry_id": attachment["entry_id"]}, None
    if action in MEMBER_ACTIONS:
        member = db.execute("SELECT id, enabled FROM ai_collab_members WHERE id=?", (target,)).fetchone()
        if member:
            return {"kind": "member", "id": member["id"], "state": "enabled" if member["enabled"] else "disabled"}, None
    kind = action.rpartition(".")[0]
    if kind in KINDS and action in CAPABILITIES:
        record = db.execute(
            "SELECT id, day, version, deleted FROM ai_collab_records WHERE id=? AND kind=?", (target, kind),
        ).fetchone()
        if record:
            return {
                "kind": kind, "id": record["id"], "day": record["day"], "revision": record["version"],
                "state": "removed" if record["deleted"] else "present",
            }, None
    return None, None


def audit_detail(audit_id: AuditID, response: Response):
    with connection() as db:
        db.execute("BEGIN")
        row = db.execute(f"SELECT {AUDIT_FIELDS}, target FROM ai_collab_audit WHERE id=?", (audit_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Audit event not found", headers=NO_STORE)
        event = dict(row)
        target = event.pop("target")
        resource, recovery = audit_context(db, event["action"], event["outcome"], target)
    response.headers.update(NO_STORE)
    return {
        "item": event, "timezone": str(local_zone()), "module": event["action"].partition(".")[0],
        "resource": resource, "recovery": recovery,
    }


def audit_page(audit_id: AuditID):
    page = FilePath(__file__).resolve().parents[1] / "web" / "collaboration-audit.html"
    return FileResponse(page, headers=NO_STORE)


def attach(app, owner, require_user):
    owner.add_api_route("/audit", list_audit, methods=["GET"])
    owner.add_api_route("/audit/{audit_id}", audit_detail, methods=["GET"])
    app.add_api_route(
        "/collaboration/audit/{audit_id}", audit_page, methods=["GET"],
        dependencies=[Depends(require_user)], include_in_schema=False,
    )
