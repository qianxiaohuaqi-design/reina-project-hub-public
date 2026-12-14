"""Human-reviewed roadmap: milestones, scoped features, and audit history.

No AI token endpoint is exposed. Future connectors must use distinct auth and permissions.
"""
from datetime import datetime
from urllib.parse import urlparse

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.storage import connection, utcnow

FEATURE_STATUSES = {"draft", "planned", "doing", "review", "blocked", "accepted"}
MILESTONE_STATUSES = {"planned", "active", "done"}


def valid_date(v):
    if v in (None, ""):
        return None
    try:
        if datetime.strptime(v, "%Y-%m-%d").strftime("%Y-%m-%d") != v:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError("Date must be YYYY-MM-DD") from exc
    return v


def url_ok(v):
    if not v:
        return ""
    u = urlparse(v)
    if u.scheme not in ("http", "https") or not u.netloc or u.username or u.password:
        raise ValueError("Evidence URL must use http(s)")
    return v


class MilestoneIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1500)
    due_date: str | None = None
    status: str = "planned"

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v):
        if not v.strip():
            raise ValueError("Title cannot be blank")
        return v.strip()

    @field_validator("due_date")
    @classmethod
    def date_valid(cls, v):
        return valid_date(v)

    @field_validator("status")
    @classmethod
    def status_valid(cls, v):
        if v not in MILESTONE_STATUSES:
            raise ValueError("Invalid milestone status")
        return v


class FeatureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(default="", max_length=2000)
    acceptance_criteria: str = Field(default="", max_length=2000)
    status: str = "draft"
    milestone_id: int | None = Field(default=None, ge=1)
    evidence_url: str = Field(default="", max_length=1000)
    acceptance_note: str = Field(default="", max_length=2000)

    @field_validator("title")
    @classmethod
    def title_valid(cls, v):
        if not v.strip():
            raise ValueError("Title cannot be blank")
        return v.strip()

    @field_validator("status")
    @classmethod
    def status_valid(cls, v):
        if v not in FEATURE_STATUSES:
            raise ValueError("Invalid feature status")
        return v

    @field_validator("evidence_url")
    @classmethod
    def evidence_valid(cls, v):
        return url_ok(v)

    @model_validator(mode="after")
    def acceptance_requires_review_note(self):
        if self.status == "accepted" and (not self.acceptance_criteria.strip() or not self.acceptance_note.strip()):
            raise ValueError("Accepted features need acceptance criteria and a human review note")
        return self


def row(x):
    return dict(x) if x is not None else None


def ensure_project(db, pid):
    if not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
        raise HTTPException(404, "Project not found")


def ensure_milestone(db, mid, pid):
    if mid is not None and not db.execute(
        "SELECT 1 FROM milestones WHERE id=? AND project_id=?", (mid, pid)
    ).fetchone():
        raise HTTPException(422, "Milestone must belong to this project")


def audit(db, pid, entity, eid, action, detail):
    db.execute("""INSERT INTO activities(project_id,entity_type,entity_id,action,actor,detail,created_at)
        VALUES(?,?,?,?,?,?,?)""", (pid, entity, eid, action, "human_ui", detail[:1500], utcnow()))


def attach_roadmap_routes(app, require_user):
    auth = Depends(require_user)

    @app.get("/api/roadmap/overview")
    def overview(_: bool = auth):
        """Read-only aggregate: draft suggestions do not affect commitment denominator."""
        with connection() as db:
            projects = db.execute("SELECT id,goal FROM projects").fetchall()
            milestones = [row(r) for r in db.execute("SELECT * FROM milestones ORDER BY position,id")]
            features = [row(r) for r in db.execute("SELECT * FROM features ORDER BY position,id")]
            activities = [row(r) for r in db.execute("SELECT * FROM activities ORDER BY id DESC LIMIT 200")]
        result = {}
        for p in projects:
            ff = [f for f in features if f["project_id"] == p["id"]]
            scoped = [f for f in ff if f["status"] != "draft"]
            accepted = [f for f in scoped if f["status"] == "accepted"]
            total = len(scoped)
            result[str(p["id"])] = {
                "goal": p["goal"],
                "planned_total": total, "accepted_total": len(accepted),
                "draft_total": len(ff)-total,
                "percent": round(len(accepted)*100/total) if total else None,
                "milestones": [m for m in milestones if m["project_id"] == p["id"]],
                "features": ff,
                "activities": [a for a in activities if a["project_id"] == p["id"]][:6],
            }
        return {"projects": result, "method": "accepted / non-draft features, equal weight; unscoped is null"}

    @app.post("/api/roadmap/projects/{project_id}/milestones", status_code=201)
    def add_milestone(project_id: int, m: MilestoneIn, _: bool = auth):
        with connection() as db:
            ensure_project(db, project_id)
            now = utcnow()
            pos = db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM milestones WHERE project_id=?", (project_id,)).fetchone()[0]
            c = db.execute("""INSERT INTO milestones(project_id,title,description,due_date,status,position,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?)""",
                           (project_id,m.title,m.description,m.due_date,m.status,pos,now,now))
            audit(db, project_id, 'milestone', c.lastrowid, 'created', m.title)
            return row(db.execute("SELECT * FROM milestones WHERE id=?", (c.lastrowid,)).fetchone())

    @app.put("/api/roadmap/milestones/{mid}")
    def edit_milestone(mid: int, m: MilestoneIn, _: bool = auth):
        with connection() as db:
            old = db.execute("SELECT * FROM milestones WHERE id=?", (mid,)).fetchone()
            if old is None: raise HTTPException(404, "Milestone not found")
            db.execute("""UPDATE milestones SET title=?,description=?,due_date=?,status=?,updated_at=? WHERE id=?""",
                       (m.title,m.description,m.due_date,m.status,utcnow(),mid))
            audit(db, old['project_id'], 'milestone', mid, 'updated', f'{old["status"]} → {m.status}: {m.title}')
            return row(db.execute("SELECT * FROM milestones WHERE id=?", (mid,)).fetchone())

    @app.delete("/api/roadmap/milestones/{mid}")
    def remove_milestone(mid: int, _: bool = auth):
        with connection() as db:
            old = db.execute("SELECT * FROM milestones WHERE id=?", (mid,)).fetchone()
            if old is None: raise HTTPException(404, "Milestone not found")
            db.execute("DELETE FROM milestones WHERE id=?", (mid,))
            audit(db, old['project_id'], 'milestone', mid, 'deleted', old['title'])
            return {"ok": True}

    @app.post("/api/roadmap/projects/{project_id}/features", status_code=201)
    def add_feature(project_id: int, f: FeatureIn, _: bool = auth):
        with connection() as db:
            ensure_project(db, project_id)
            ensure_milestone(db, f.milestone_id, project_id)
            now = utcnow()
            pos = db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM features WHERE project_id=?", (project_id,)).fetchone()[0]
            c = db.execute("""INSERT INTO features(project_id,milestone_id,title,description,acceptance_criteria,status,evidence_url,acceptance_note,accepted_at,position,created_at,updated_at)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (project_id,f.milestone_id,f.title,f.description,f.acceptance_criteria,f.status,f.evidence_url,f.acceptance_note,now if f.status=='accepted' else None,pos,now,now))
            audit(db,project_id,'feature',c.lastrowid,'created', f'{f.status}: {f.title}')
            return row(db.execute("SELECT * FROM features WHERE id=?",(c.lastrowid,)).fetchone())

    @app.put("/api/roadmap/features/{fid}")
    def edit_feature(fid: int, f: FeatureIn, _: bool = auth):
        with connection() as db:
            old = db.execute("SELECT * FROM features WHERE id=?", (fid,)).fetchone()
            if old is None: raise HTTPException(404,"Feature not found")
            ensure_milestone(db, f.milestone_id, old['project_id'])
            accepted_at = (old['accepted_at'] or utcnow()) if old['status']=='accepted' and f.status=='accepted' else utcnow() if f.status=='accepted' else None
            db.execute("""UPDATE features SET milestone_id=?,title=?,description=?,acceptance_criteria=?,status=?,evidence_url=?,acceptance_note=?,accepted_at=?,updated_at=? WHERE id=?""",
                       (f.milestone_id,f.title,f.description,f.acceptance_criteria,f.status,f.evidence_url,f.acceptance_note,accepted_at,utcnow(),fid))
            audit(db, old['project_id'], 'feature', fid, 'updated', f'{old["status"]} → {f.status}: {f.title}')
            return row(db.execute("SELECT * FROM features WHERE id=?", (fid,)).fetchone())

    @app.delete("/api/roadmap/features/{fid}")
    def remove_feature(fid: int, _: bool = auth):
        with connection() as db:
            old = db.execute("SELECT * FROM features WHERE id=?", (fid,)).fetchone()
            if old is None: raise HTTPException(404,"Feature not found")
            db.execute("DELETE FROM features WHERE id=?", (fid,))
            audit(db, old['project_id'], 'feature', fid, 'deleted', old['title'])
            return {"ok": True}

    @app.get("/api/roadmap/activity")
    def get_activities(project_id: int | None = None, _: bool = auth):
        with connection() as db:
            if project_id is not None:
                ensure_project(db,project_id)
                return [row(r) for r in db.execute("SELECT * FROM activities WHERE project_id=? ORDER BY id DESC LIMIT 40", (project_id,))]
            return [row(r) for r in db.execute("SELECT * FROM activities ORDER BY id DESC LIMIT 100")]
