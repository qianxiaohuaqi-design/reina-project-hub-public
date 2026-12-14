"""Transactional daily/shared records, independent of legacy personal notes."""
import hashlib
import json
import re
from datetime import date, datetime
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_serializer, model_validator

from app.ai_collaboration import Resource
from app import ai_collaboration as policy
from app.storage import utcnow

KINDS = {
    "daily.goal", "daily.calendar", "daily.mood", "daily.sticker", "daily.note",
    "shared.goal", "shared.calendar", "shared.message", "shared.memory", "shared.focus", "shared.report",
}
HUMAN = "human"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def initialize(db):
    for sql in (
        """CREATE TABLE IF NOT EXISTS ai_collab_records (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, owner TEXT NOT NULL,
            day TEXT NOT NULL, content TEXT NOT NULL, version INTEGER NOT NULL,
            created_by TEXT NOT NULL, updated_by TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0
        )""",
        """CREATE UNIQUE INDEX IF NOT EXISTS ai_collab_single_day
            ON ai_collab_records(kind,owner,day)
            WHERE deleted=0 AND kind IN ('daily.mood','daily.note')""",
        """CREATE TABLE IF NOT EXISTS ai_collab_audit (
            id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
            target TEXT NOT NULL, outcome TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS ai_collab_requests (
            id TEXT PRIMARY KEY, member_id TEXT NOT NULL, issuer TEXT NOT NULL,
            family TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
            proposal TEXT NOT NULL, capability TEXT NOT NULL, policy_revision INTEGER NOT NULL,
            state TEXT NOT NULL, expires_at TEXT NOT NULL, result TEXT,
            UNIQUE(member_id,request_id)
        )""",
    ):
        db.execute(sql)


def prune_requests(db):
    # Keep state, fingerprints, receipts and audit; discard expired or terminal payloads.
    db.execute("""UPDATE ai_collab_requests SET state='expired',proposal='null',before_json='null'
        WHERE state IN ('pending','approved') AND expires_at<=?""",(utcnow(),))
    db.execute("""UPDATE ai_collab_requests SET proposal='null',before_json='null'
        WHERE state NOT IN ('pending','approved') AND (proposal!='null' OR before_json!='null')""")


def pending_budget(db,member,proposal,before):
    size=len(canonical(proposal).encode("utf-8"))+len(canonical(before).encode("utf-8"))
    count,total=db.execute("""SELECT COUNT(*),COALESCE(SUM(length(CAST(proposal AS BLOB))+
        length(CAST(before_json AS BLOB))),0) FROM ai_collab_requests
        WHERE member_id=? AND state IN ('pending','approved') AND expires_at>?""",(member,utcnow())).fetchone()
    if count>=50 or size+total>16_000_000:
        raise HTTPException(429,"Outstanding approval storage budget exceeded")


class ReportEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    label: str = Field(min_length=1, max_length=180)
    url: str = Field(min_length=1, max_length=2048, description="Absolute HTTP(S) URL without credentials.")

    @field_validator("label")
    @classmethod
    def validate_label(cls, value):
        if not value.strip():
            raise ValueError("evidence label is required")
        return value

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        authority = re.match(r"https?://([^/?#]+)", value, re.IGNORECASE)
        if (not authority or "@" in authority[1] or
                re.search(r"[\s\x00-\x1f\x7f-\x9f\ufeff\\]|%(?:0[0-9a-f]|1[0-9a-f]|7f)", value, re.IGNORECASE)):
            raise ValueError("evidence requires an absolute HTTP(S) URL without credentials or control characters")
        # Validate host and port while retaining the complete submitted URL.
        HttpUrl(value)
        return value


class Content(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(default="", max_length=180)
    text: str = Field(default="", max_length=10000)
    start: str | None = Field(default=None, max_length=40)
    end: str | None = Field(default=None, max_length=40)
    completed: bool = False
    participants: list[str] = Field(default_factory=list, max_length=30)


class ReportContent(Content):
    period_start: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                                     description="First included date of a shared.report (YYYY-MM-DD).")
    period_end: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                                   description="Last included date of a shared.report (YYYY-MM-DD).")
    evidence: list[ReportEvidence] = Field(default_factory=list, max_length=20,
                                           description="References attached to a shared.report.")

    @model_validator(mode="after")
    def validate_period(self):
        if (self.period_start is None) != (self.period_end is None):
            raise ValueError("report period requires a start date and an end date")
        if self.period_start is not None:
            if date.fromisoformat(self.period_start) > date.fromisoformat(self.period_end):
                raise ValueError("report period end cannot precede its start")
        return self

    @model_serializer(mode="wrap")
    def serialize_report(self, handler):
        value = handler(self)
        # Keep the pre-feature content shape and idempotency fingerprint for unstructured reports.
        if self.period_start is None:
            value.pop("period_start", None)
            value.pop("period_end", None)
        if not self.evidence:
            value.pop("evidence", None)
        return value


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: str
    action: Literal["create", "update", "delete", "complete"]
    owner: str = Field(min_length=1, max_length=100)
    day: str
    record_id: str | None = Field(default=None, max_length=100)
    expected_version: int | None = Field(default=None, ge=1)
    content: Content | ReportContent | None = None
    request_id: str = Field(pattern=r"^[A-Za-z0-9._:-]{12,100}$")

    @model_validator(mode="after")
    def validate_change(self):
        if self.kind not in KINDS:
            raise ValueError("unsupported record kind")
        if date.fromisoformat(self.day).isoformat() != self.day:
            raise ValueError("invalid date")
        if self.action == "create":
            if self.record_id is not None or self.expected_version is not None or self.content is None:
                raise ValueError("invalid create")
        elif self.record_id is None or self.expected_version is None:
            raise ValueError("version required")
        if self.action == "update" and self.content is None:
            raise ValueError("content required")
        if self.action in ("delete", "complete") and self.content is not None:
            raise ValueError("unexpected content")
        if self.action == "complete" and self.kind not in ("daily.goal", "shared.goal"):
            raise ValueError("only goals may be completed")
        if self.content:
            content = self.content
            if isinstance(content, ReportContent) and self.kind != "shared.report":
                raise ValueError("report period and evidence are only available for shared.report")
            if not content.title.strip() and not content.text.strip():
                raise ValueError("empty record")
            if len(set(content.participants)) != len(content.participants):
                raise ValueError("duplicate participants")
            if self.kind.startswith("daily.") and content.participants:
                raise ValueError("private record cannot have participants")
            if (content.start is None) != (content.end is None):
                raise ValueError("start and end must be supplied together")
            if content.start is not None:
                start, end = datetime.fromisoformat(content.start), datetime.fromisoformat(content.end)
                if start.tzinfo is None or end.tzinfo is None or start >= end:
                    raise ValueError("valid timezone-aware interval required")
        return self


def member_exists(db, member):
    return member == HUMAN or db.execute("SELECT 1 FROM ai_collab_members WHERE id=?", (member,)).fetchone() is not None


def audit(db, actor, action, target, outcome):
    db.execute("INSERT INTO ai_collab_audit(actor,action,target,outcome,created_at) VALUES(?,?,?,?,?)",
               (actor, action, target, outcome, utcnow()))


def view(row):
    value = dict(row)
    value["content"] = json.loads(value["content"])
    return value


def resource(row):
    return Resource("record:" + row["id"], row["owner"], ("owner:" + row["owner"], "kind:" + row["kind"]))


def read_capability(kind):
    return kind + (".read" if kind in ("daily.mood", "daily.note") else ".list")


def capability(change):
    if change.kind in ("daily.mood", "daily.note") and change.action in ("create", "update"):
        return change.kind + ".write"
    return change.kind + "." + change.action


def plan(db, change, actor, grant=None):
    if grant is not None:
        if change.action=="create":
            target=Resource("owner:"+change.owner,change.owner,("kind:"+change.kind,))
        else:
            target_row=db.execute("SELECT * FROM ai_collab_records WHERE id=? AND deleted=0",(change.record_id,)).fetchone()
            if not target_row or target_row["owner"]!=change.owner or target_row["kind"]!=change.kind or target_row["day"]!=change.day:
                raise HTTPException(404,"Record unavailable")
            target=resource(target_row)
        if policy.decision(db,*grant,capability(change),(target,))=="deny":
            raise HTTPException(403,"Operation not granted")
    if not member_exists(db, change.owner):
        raise HTTPException(404, "Record owner unavailable")
    if change.content:
        for participant in change.content.participants:
            if not member_exists(db, participant):
                raise HTTPException(422, "Unknown participant")
    if change.kind.startswith("shared.") and actor != HUMAN and change.owner != actor and change.action == "create":
        raise HTTPException(403, "Shared content owner must be the acting member")
    if change.action == "create":
        if actor != HUMAN and change.kind.endswith(".goal") and change.content.completed:
            raise HTTPException(422, "Create the goal before completing it")
        return Resource("owner:" + change.owner, change.owner, ("kind:" + change.kind,)), None
    row = db.execute("SELECT * FROM ai_collab_records WHERE id=? AND deleted=0", (change.record_id,)).fetchone()
    if (not row or row["owner"] != change.owner or row["kind"] != change.kind or row["day"] != change.day):
        raise HTTPException(404, "Record unavailable")
    if change.kind.startswith("shared.") and actor != HUMAN and change.owner != actor:
        original = json.loads(row["content"])
        if (actor not in original.get("participants", []) or
                change.kind not in ("shared.goal", "shared.calendar", "shared.focus") or
                change.action not in ("update", "complete")):
            raise HTTPException(403, "Shared record is not editable by this member")
        if change.content is not None and change.content.participants != original.get("participants", []):
            raise HTTPException(403, "Only the owner may change participants")
    if row["version"] != change.expected_version:
        raise HTTPException(409, "Record revision changed")
    if actor != HUMAN and change.kind.endswith(".goal") and change.action == "update":
        if change.content.completed != json.loads(row["content"]).get("completed", False):
            raise HTTPException(422, "Use the goal completion operation")
    return resource(row), row


def apply(db, change, actor, existing):
    now = utcnow()
    if change.action == "create":
        record_id = str(uuid4())
        db.execute("""INSERT INTO ai_collab_records
            (id,kind,owner,day,content,version,created_by,updated_by,created_at,updated_at)
            VALUES(?,?,?,?,?,1,?,?,?,?)""", (record_id, change.kind, change.owner, change.day,
                canonical(change.content.model_dump()), actor, actor, now, now))
        revision = 1
    else:
        record_id = existing["id"]
        revision = existing["version"] + 1
        content = json.loads(existing["content"])
        if change.action == "update":
            content = change.content.model_dump()
        elif change.action == "complete":
            content["completed"] = True
        db.execute("""UPDATE ai_collab_records SET content=?,version=?,updated_by=?,updated_at=?,deleted=?
            WHERE id=?""", (canonical(content), revision, actor, now,
                            int(change.action == "delete"), record_id))
    audit(db, actor, capability(change), record_id, "applied")
    return {"record_id": record_id, "version": revision, "state": "applied"}


def visible_shared(row, actor):
    return (not row["kind"].startswith("shared.") or actor == HUMAN or row["owner"] == actor
            or actor in json.loads(row["content"]).get("participants", []))
