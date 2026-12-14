"""Reina's single-user project hub API and static frontend."""
import hashlib
import hmac
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response, Depends
from fastapi.responses import FileResponse, JSONResponse, Response as PlainResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.storage import connection, init_db, utcnow
from app.engagement import write_activity, attach_engagement_routes
from app.studio import init_studio
from app.studio_agent import attach_studio_agent, init_studio_agent
from app.studio_routes import attach_studio
from app.project_mcp import attach_project_mcp, init_project_mcp
from app.collaboration_routes import attach as attach_collaboration, initialize as init_collaboration

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
STUDIO_WEB = ROOT / "studio-ui" / "dist"
SESSION_DAYS = 14
COOKIE = "workspace_session"
VALID_PROJECT_STATUSES = {"active", "planned", "paused", "ready", "archived"}
VALID_TASK_STATUSES = {"todo", "doing", "done"}
VALID_PRIORITIES = {"low", "medium", "high"}
VALID_ACCENTS = {"sky", "blue", "purple", "mint", "indigo", "amber", "rose", "slate", "peach", "cyan"}
LOGIN_ATTEMPTS = defaultdict(deque)

@asynccontextmanager
async def lifespan(_app):
    password = os.getenv("WORKSPACE_PASSWORD", "")
    if len(password) < 12 or password == "REPLACE_WITH_A_UNIQUE_PASSWORD_AT_LEAST_12_CHARS":
        raise RuntimeError("Set WORKSPACE_PASSWORD to a unique password of at least 12 characters")
    if os.getenv("SESSION_SECURE", "false").lower() == "true" and not os.getenv("APP_ORIGIN", "").startswith("https://"):
        raise RuntimeError("APP_ORIGIN must be https://... when SESSION_SECURE=true")
    init_db()
    with connection() as db:
        init_studio(db)
        init_studio_agent(db)
        init_project_mcp(db)
        init_collaboration(db)
    yield


app = FastAPI(title="Reina Project Hub", docs_url=None, redoc_url=None,
              openapi_url=None, lifespan=lifespan)
hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",") if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    if response.status_code == 307:
        # Keep the browser's original scheme when a proxy terminates HTTPS.
        origin = f"{request.url.scheme}://{request.url.netloc}"
        location = response.headers.get("Location", "")
        if location.startswith(origin + "/") and not location.startswith((origin + "//", origin + "/\\\\")):
            response.headers["Location"] = location[len(origin):]
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if os.getenv("SESSION_SECURE", "false").lower() == "true":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method in {"POST", "PATCH", "PUT", "DELETE"}:
        if request.headers.get("X-Workspace-Request") != "1":
            return JSONResponse({"detail": "Missing request verification header"}, status_code=403)
        origin = request.headers.get("Origin")
        allowed = os.getenv("APP_ORIGIN", "").rstrip("/")
        if origin and allowed and origin.rstrip("/") != allowed:
            return JSONResponse({"detail": "Origin not allowed"}, status_code=403)
    return await call_next(request)


def safe_dict(row):
    return dict(row) if row is not None else None


def iso_date(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("Date must be YYYY-MM-DD")
    try:
        if datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") != value:
            raise ValueError
    except ValueError:
        raise ValueError("Date must be YYYY-MM-DD")
    return value


def valid_url(value):
    value = (value or "").strip()
    if not value:
        return ""
    u = urlparse(value)
    if u.scheme not in {"https", "http"} or not u.netloc or u.username or u.password:
        raise ValueError("Please enter an http(s) URL")
    return value


class Login(BaseModel):
    password: str = Field(min_length=1, max_length=512)


class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    category: str = Field(default="产品", max_length=40)
    status: str = "planned"
    next_step: str = Field(default="", max_length=600)
    description: str = Field(default="", max_length=1500)
    goal: str = Field(default="", max_length=3000)
    repo_url: str = Field(default="", max_length=1000)
    due_date: str | None = None
    accent: str = "sky"

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v):
        if not v.strip(): raise ValueError("Name is required")
        return v.strip()

    @field_validator("status")
    @classmethod
    def project_status(cls, v):
        if v not in VALID_PROJECT_STATUSES: raise ValueError("Invalid project status")
        return v

    @field_validator("accent")
    @classmethod
    def accent_valid(cls, v):
        if v not in VALID_ACCENTS: raise ValueError("Invalid color")
        return v

    @field_validator("due_date")
    @classmethod
    def date_valid(cls, v): return iso_date(v)

    @field_validator("repo_url")
    @classmethod
    def url_valid(cls, v): return valid_url(v)


class TaskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(default="", max_length=2000)
    project_id: int | None = Field(default=None, ge=1)
    status: str = "todo"
    priority: str = "medium"
    due_date: str | None = None
    plan_date: str | None = None

    @field_validator("title")
    @classmethod
    def task_title(cls, v):
        if not v.strip(): raise ValueError("Title is required")
        return v.strip()

    @field_validator("status")
    @classmethod
    def task_status(cls, v):
        if v not in VALID_TASK_STATUSES: raise ValueError("Invalid task status")
        return v

    @field_validator("priority")
    @classmethod
    def priority_valid(cls, v):
        if v not in VALID_PRIORITIES: raise ValueError("Invalid priority")
        return v

    @field_validator("due_date", "plan_date")
    @classmethod
    def date_valid(cls, v): return iso_date(v)


def require_user(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Login required")
    digest = hashlib.sha256(token.encode()).hexdigest()
    with connection() as db:
        s = db.execute("SELECT expires_at FROM sessions WHERE token_hash=?", (digest,)).fetchone()
        if s is None or s["expires_at"] <= utcnow():
            raise HTTPException(401, "Session expired")
    return True


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/session")
def session(_: bool = Depends(require_user)):
    return {"authenticated": True}


@app.post("/api/login")
def login(payload: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "unknown"
    attempts = LOGIN_ATTEMPTS[ip]
    now = time.monotonic()
    while attempts and attempts[0] < now - 600:
        attempts.popleft()
    if len(attempts) >= 6:
        raise HTTPException(429, "Too many login attempts. Try again later.")
    password = os.environ["WORKSPACE_PASSWORD"]
    a = hashlib.sha256(payload.password.encode()).digest()
    b = hashlib.sha256(password.encode()).digest()
    if not hmac.compare_digest(a, b):
        attempts.append(now)
        raise HTTPException(401, "Wrong password")
    attempts.clear()
    token = secrets.token_urlsafe(48)
    digest = hashlib.sha256(token.encode()).hexdigest()
    issued = datetime.now(timezone.utc)
    with connection() as db:
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (issued.isoformat(timespec="seconds"),))
        db.execute("INSERT INTO sessions(token_hash,created_at,expires_at) VALUES (?,?,?)", (
            digest, issued.isoformat(timespec="seconds"),
            (issued+timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
        ))
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS*86400, httponly=True,
                        secure=os.getenv("SESSION_SECURE", "false").lower()=="true",
                        samesite="strict", path="/")
    return {"authenticated": True}


@app.post("/api/logout")
def logout(request: Request, response: Response, _: bool = Depends(require_user)):
    token = request.cookies.get(COOKIE)
    with connection() as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
    response.delete_cookie(COOKIE, path="/", samesite="strict", secure=os.getenv("SESSION_SECURE", "false").lower()=="true")
    return {"ok": True}


@app.get("/api/projects")
def projects(_: bool = Depends(require_user)):
    with connection() as db:
        rows = db.execute("""SELECT p.*, (SELECT COUNT(*) FROM tasks WHERE project_id=p.id) task_total,
              (SELECT COUNT(*) FROM tasks WHERE project_id=p.id AND status='done') task_done
              FROM projects p ORDER BY position, id""").fetchall()
    return [safe_dict(x) for x in rows]


def project_values(p: ProjectIn):
    return (p.name, p.category, p.status, p.next_step, p.description, p.repo_url, p.due_date, p.accent, p.goal)


@app.post("/api/projects", status_code=201)
def create_project(p: ProjectIn, _: bool = Depends(require_user)):
    now = utcnow()
    with connection() as db:
        position = db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM projects").fetchone()[0]
        cursor = db.execute("""INSERT INTO projects(name,category,status,next_step,description,repo_url,due_date,accent,goal,position,created_at,updated_at)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (*project_values(p), position, now, now))
        write_activity(db, cursor.lastrowid, "project", cursor.lastrowid, "created", detail=p.name)
        row = db.execute("SELECT * FROM projects WHERE id=?", (cursor.lastrowid,)).fetchone()
        return safe_dict(row)


@app.put("/api/projects/{id}")
def update_project(id: int, p: ProjectIn, _: bool = Depends(require_user)):
    with connection() as db:
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (id,)).fetchone(): raise HTTPException(404, "Project not found")
        db.execute("""UPDATE projects SET name=?,category=?,status=?,next_step=?,description=?,repo_url=?,due_date=?,accent=?,goal=?,updated_at=? WHERE id=?""",
                   (*project_values(p), utcnow(), id))
        write_activity(db, id, "project", id, "updated", detail=p.name)
        return safe_dict(db.execute("SELECT * FROM projects WHERE id=?", (id,)).fetchone())


@app.delete("/api/projects/{id}")
def delete_project(id: int, _: bool = Depends(require_user)):
    with connection() as db:
        cursor = db.execute("DELETE FROM projects WHERE id=?", (id,))
        if not cursor.rowcount: raise HTTPException(404, "Project not found")
    return {"ok": True}


@app.get("/api/tasks")
def tasks(_: bool = Depends(require_user)):
    with connection() as db:
        rows = db.execute("SELECT * FROM tasks ORDER BY CASE WHEN status='done' THEN 1 ELSE 0 END, COALESCE(plan_date,due_date,'9999-12-31'), id DESC").fetchall()
    return [safe_dict(x) for x in rows]


def task_values(t: TaskIn):
    return (t.title,t.description,t.project_id,t.status,t.priority,t.due_date,t.plan_date)


def project_exists(db, id):
    if id is not None and db.execute("SELECT 1 FROM projects WHERE id=?", (id,)).fetchone() is None:
        raise HTTPException(422,"Project does not exist")


@app.post("/api/tasks", status_code=201)
def create_task(t: TaskIn, _: bool = Depends(require_user)):
    now = utcnow()
    with connection() as db:
        project_exists(db, t.project_id)
        c = db.execute("""INSERT INTO tasks(title,description,project_id,status,priority,due_date,plan_date,completed_at,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?)""", (*task_values(t), now if t.status=="done" else None, now, now))
        write_activity(db, t.project_id, "task", c.lastrowid, "created", detail=t.title)
        if t.status == "done":
            write_activity(db, t.project_id, "task", c.lastrowid, "completed", detail=t.title)
        return safe_dict(db.execute("SELECT * FROM tasks WHERE id=?", (c.lastrowid,)).fetchone())


@app.put("/api/tasks/{id}")
def update_task(id: int, t: TaskIn, _: bool = Depends(require_user)):
    with connection() as db:
        project_exists(db, t.project_id)
        old = db.execute("SELECT * FROM tasks WHERE id=?", (id,)).fetchone()
        if old is None: raise HTTPException(404,"Task not found")
        completed = old["completed_at"] if old["status"] == "done" and t.status == "done" else utcnow() if t.status=="done" else None
        db.execute("""UPDATE tasks SET title=?,description=?,project_id=?,status=?,priority=?,due_date=?,plan_date=?,completed_at=?,updated_at=? WHERE id=?""",
                   (*task_values(t), completed, utcnow(), id))
        if old["status"] != t.status:
            action = "completed" if t.status == "done" else "reopened" if old["status"] == "done" else "status_changed"
            write_activity(db, t.project_id, "task", id, action,
                           detail=f'{old["status"]} → {t.status}: {t.title}')
        else:
            write_activity(db, t.project_id, "task", id, "updated", detail=t.title)
        return safe_dict(db.execute("SELECT * FROM tasks WHERE id=?", (id,)).fetchone())


@app.delete("/api/tasks/{id}")
def delete_task(id: int, _: bool = Depends(require_user)):
    with connection() as db:
        old = db.execute("SELECT * FROM tasks WHERE id=?", (id,)).fetchone()
        if old is None: raise HTTPException(404, "Task not found")
        # Retain audit but no personal task title if it is intentionally removed.
        write_activity(db, old["project_id"], "task", id, "deleted", detail="任务已删除")
        db.execute("DELETE FROM tasks WHERE id=?", (id,))
    return {"ok":True}


@app.get("/api/export")
def export_data(_: bool = Depends(require_user)):
    with connection() as db:
        projects_data = [safe_dict(x) for x in db.execute("SELECT * FROM projects ORDER BY position,id").fetchall()]
        tasks_data = [safe_dict(x) for x in db.execute("SELECT * FROM tasks ORDER BY id").fetchall()]
    with connection() as db:
        milestones = [safe_dict(x) for x in db.execute("SELECT * FROM milestones ORDER BY id").fetchall()]
        features = [safe_dict(x) for x in db.execute("SELECT * FROM features ORDER BY id").fetchall()]
        activities = [safe_dict(x) for x in db.execute("SELECT * FROM activities ORDER BY id").fetchall()]
        daily_notes = [safe_dict(x) for x in db.execute("SELECT * FROM daily_notes ORDER BY day").fetchall()]
    payload = {"format":"reina-project-hub-export-v3", "exported_at":utcnow(), "projects":projects_data, "tasks":tasks_data,
               "milestones":milestones, "features":features, "activities":activities, "daily_notes":daily_notes}
    return Response(content=json.dumps(payload, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="project-hub-backup.json"'})


# Roadmap routes share session-cookie authentication; no machine token or MCP is enabled.
from app.roadmap import attach_roadmap_routes
attach_roadmap_routes(app, require_user)
attach_engagement_routes(app, require_user)
from app.agent_api import attach_agent_routes
attach_agent_routes(app)
attach_studio(app, require_user)
attach_studio_agent(app, require_user)
attach_project_mcp(app, require_user)
attach_collaboration(app, require_user)


@app.get("/")
def home():
    return FileResponse(WEB / "index.html")


@app.get("/collaboration/")
def collaboration_page(_: bool = Depends(require_user)):
    return FileResponse(WEB / "collaboration.html", headers={"Cache-Control": "no-store"})


@app.get("/mcp-review/")
def project_review_page():
    if os.getenv('DAYLIGHT_PROJECT_MCP_ENABLED', '').casefold() != 'true':
        raise HTTPException(404, 'Project MCP is disabled')
    return FileResponse(WEB / "project-mcp-review.html", headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/studio/")
def studio_page():
    page = STUDIO_WEB / "index.html"
    if not page.is_file():
        return PlainResponse("Studio assets not built. See design/studio/CODEX_HANDOFF.md.", status_code=503)
    return FileResponse(page, headers={"Cache-Control": "no-cache"})


if (STUDIO_WEB / "assets").is_dir():
    app.mount("/studio/assets", StaticFiles(directory=STUDIO_WEB / "assets"), name="studio_assets")
