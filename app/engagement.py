"""Daily journal, explicit task history and project activity calendar.

Dates are computed in the configured WORKSPACE_TIMEZONE, never by slicing UTC.
Only recorded events count as work; no inferred or invented hours.
"""
import json
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.storage import connection, utcnow

STICKERS = {"🌱", "✨", "📚", "💻", "☕", "🌙", "🎨", "🧩", "🎯", "🌸", "🧠", "🌈"}
MOODS = {"", "great", "good", "neutral", "tired", "low"}


def local_zone():
    try:
        return ZoneInfo(os.getenv("WORKSPACE_TIMEZONE", "Asia/Tokyo"))
    except ZoneInfoNotFoundError as exc:
        raise RuntimeError("WORKSPACE_TIMEZONE must be a valid IANA timezone") from exc


def on_day(iso: str) -> str:
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(local_zone()).date().isoformat()


def write_activity(db, project_id, entity_type, entity_id, action, *, actor="human_ui", detail=""):
    db.execute("""INSERT INTO activities(project_id,entity_type,entity_id,action,actor,detail,created_at)
                  VALUES(?,?,?,?,?,?,?)""", (project_id, entity_type, entity_id, action, actor, detail[:1500], utcnow()))


def validate_day(value: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise ValueError("Date must be YYYY-MM-DD") from exc
    return value


class DailyNoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mood: str = ""
    stickers: list[str] = Field(default_factory=list, max_length=6)
    note: str = Field(default="", max_length=1500)

    @field_validator("mood")
    @classmethod
    def mood_valid(cls, v):
        if v not in MOODS:
            raise ValueError("Unknown mood")
        return v

    @field_validator("stickers")
    @classmethod
    def stickers_valid(cls, v):
        if any(s not in STICKERS for s in v) or len(set(v)) != len(v):
            raise ValueError("Unknown or duplicate stickers")
        return v


def daily_payload(row):
    if row is None:
        return {"mood": "", "stickers": [], "note": "", "updated_at": None}
    r = dict(row)
    r["stickers"] = json.loads(r["stickers"])
    return r


def heatmap_data(start: str, end: str, *, include_private_notes: bool = False):
    """Return daily activity metrics; private notes are opt-in for logged-in web routes only.

    An Agent caller must never read daily_notes from the database or receive
    mood, sticker, note or updated-at fields, even for empty days.
    """
    start_d, end_d = date.fromisoformat(start), date.fromisoformat(end)
    if end_d < start_d or (end_d - start_d).days > 365:
        raise HTTPException(422, "Date range must be 1–366 days")
    # Longest supported local UTC window (IANA offsets max +/-14h); avoid losing boundary events.
    lo = (datetime.combine(start_d - timedelta(days=2), datetime.min.time(), timezone.utc)).isoformat()
    hi = (datetime.combine(end_d + timedelta(days=2), datetime.min.time(), timezone.utc)).isoformat()
    privacy_filter = '' if include_private_notes else " AND entity_type!='daily_note'"
    with connection() as db:
        events = [dict(r) for r in db.execute(
            "SELECT id,project_id,entity_type,entity_id,action,actor,created_at FROM activities WHERE created_at>=? AND created_at<=?"
            + privacy_filter + " ORDER BY id",
            (lo, hi))]
        notes = ({r["day"]: daily_payload(r) for r in db.execute(
            "SELECT * FROM daily_notes WHERE day>=? AND day<=?", (start, end))}
            if include_private_notes else {})
        # Existing V0.1 tasks finished before completion events existed: best-effort baseline.
        legacy = [dict(r) for r in db.execute(
            """SELECT id,project_id,completed_at FROM tasks t
               WHERE status='done' AND completed_at IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM activities a
                   WHERE a.entity_type='task' AND a.entity_id=t.id AND a.action='completed')""")]
    counts = defaultdict(lambda: {"completed_tasks": 0, "projects": set(), "events": 0})
    for e in events:
        d = on_day(e["created_at"])
        if d < start or d > end:
            continue
        item = counts[d]
        item["events"] += 1
        if e["action"] == "completed" and e["entity_type"] == "task":
            item["completed_tasks"] += 1
        if e["project_id"] is not None:
            item["projects"].add(e["project_id"])
    for t in legacy:
        try:
            d = on_day(t["completed_at"])
        except (TypeError, ValueError):
            continue
        if start <= d <= end:
            counts[d]["completed_tasks"] += 1
            if t["project_id"] is not None:
                counts[d]["projects"].add(t["project_id"])
    out = []
    d = start_d
    while d <= end_d:
        day = d.isoformat()
        c = counts[day]
        metrics = {"day": day, "completed_tasks": c["completed_tasks"],
                   "active_projects": len(c["projects"]), "events": c["events"]}
        if include_private_notes:
            metrics.update(notes.get(day, daily_payload(None)))
        out.append(metrics)
        d += timedelta(days=1)
    return {"start": start, "end": end, "timezone": str(local_zone()), "days": out,
            "caveat": "Event history starts when V0.3 is enabled; earlier completed tasks are best-effort."}


def attach_engagement_routes(app, require_user):
    auth = Depends(require_user)

    @app.get("/api/calendar/heatmap")
    def heatmap(start: str, end: str, _: bool = auth):
        try:
            start, end = validate_day(start), validate_day(end)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return heatmap_data(start, end, include_private_notes=True)

    @app.get("/api/calendar/days/{day}")
    def get_day(day: str, _: bool = auth):
        try:
            day = validate_day(day)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with connection() as db:
            rec = db.execute("SELECT * FROM daily_notes WHERE day=?", (day,)).fetchone()
        return {"day": day, **daily_payload(rec)}

    @app.put("/api/calendar/days/{day}")
    def save_day(day: str, n: DailyNoteIn, _: bool = auth):
        try:
            day = validate_day(day)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with connection() as db:
            db.execute("""INSERT INTO daily_notes(day,mood,stickers,note,updated_at)
                VALUES(?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET
                mood=excluded.mood, stickers=excluded.stickers,
                note=excluded.note,updated_at=excluded.updated_at""",
                (day, n.mood, json.dumps(n.stickers, ensure_ascii=False), n.note, utcnow()))
            write_activity(db,None,"daily_note",None,"updated",detail=f"{day}: 每日印记与备注")
            return {"day": day, **daily_payload(db.execute("SELECT * FROM daily_notes WHERE day=?", (day,)).fetchone())}
