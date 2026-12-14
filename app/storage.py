"""Small single-user SQLite store. A connection is opened per operation."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = None


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db(data_dir: str | None = None):
    global DB_PATH
    root = Path(data_dir or os.getenv("DATA_DIR", "./data")).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    DB_PATH = root / "workspace.sqlite"
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT NOT NULL,
          category TEXT NOT NULL DEFAULT '产品',
          status TEXT NOT NULL DEFAULT 'planned',
          next_step TEXT NOT NULL DEFAULT '',
          description TEXT NOT NULL DEFAULT '',
          repo_url TEXT NOT NULL DEFAULT '',
          due_date TEXT,
          accent TEXT NOT NULL DEFAULT 'sky',
          position INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tasks (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          title TEXT NOT NULL,
          description TEXT NOT NULL DEFAULT '',
          project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
          status TEXT NOT NULL DEFAULT 'todo',
          priority TEXT NOT NULL DEFAULT 'medium',
          due_date TEXT,
          plan_date TEXT,
          completed_at TEXT,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
        CREATE INDEX IF NOT EXISTS idx_tasks_dates ON tasks(due_date,plan_date);
        CREATE TABLE IF NOT EXISTS sessions (
          token_hash TEXT PRIMARY KEY,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS agent_requests (
          idempotency_key TEXT PRIMARY KEY,
          action TEXT NOT NULL,
          payload_hash TEXT NOT NULL DEFAULT '',
          response_json TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS daily_notes (
          day TEXT PRIMARY KEY,
          mood TEXT NOT NULL DEFAULT '',
          stickers TEXT NOT NULL DEFAULT '[]',
          note TEXT NOT NULL DEFAULT '',
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS app_meta (
          key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS milestones (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
          due_date TEXT, status TEXT NOT NULL DEFAULT 'planned',
          position INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS features (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
          milestone_id INTEGER REFERENCES milestones(id) ON DELETE SET NULL,
          title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
          acceptance_criteria TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'draft',
          evidence_url TEXT NOT NULL DEFAULT '',
          acceptance_note TEXT NOT NULL DEFAULT '', accepted_at TEXT,
          position INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_features_project ON features(project_id, status);
        CREATE INDEX IF NOT EXISTS idx_milestones_project ON milestones(project_id);
        CREATE TABLE IF NOT EXISTS activities (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
          entity_type TEXT NOT NULL, entity_id INTEGER, action TEXT NOT NULL,
          actor TEXT NOT NULL DEFAULT 'human_ui',
          detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_activities_project ON activities(project_id, id DESC);
        CREATE INDEX IF NOT EXISTS idx_activities_type_action_date ON activities(entity_type, action, created_at);
        """)
        cols = {r['name'] for r in db.execute("PRAGMA table_info(projects)")}
        if 'goal' not in cols:
            db.execute("ALTER TABLE projects ADD COLUMN goal TEXT NOT NULL DEFAULT ''")
        agent_cols = {r['name'] for r in db.execute("PRAGMA table_info(agent_requests)")}
        if 'payload_hash' not in agent_cols:
            db.execute("ALTER TABLE agent_requests ADD COLUMN payload_hash TEXT NOT NULL DEFAULT ''")
        # Seed only once. Existing databases are never overwritten or silently expanded.
        if db.execute("SELECT 1 FROM app_meta WHERE key='seeded'").fetchone() is None:
            if db.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
                seed_projects(db)
            db.execute("INSERT INTO app_meta(key,value) VALUES('seeded','1')")


@contextmanager
def connection():
    if DB_PATH is None:
        raise RuntimeError("Database not initialized")
    db = sqlite3.connect(str(DB_PATH), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=15000")
    db.execute("PRAGMA journal_mode=WAL")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def seed_projects(db):
    now = utcnow()
    seed_file = Path(__file__).with_name("owner-projects.json")
    if not seed_file.is_file():
        return
    values = json.loads(seed_file.read_text(encoding="utf-8"))
    for idx, (name,category,status,next_step,description,repo_url,accent) in enumerate(values):
        db.execute("""INSERT INTO projects (name,category,status,next_step,description,repo_url,accent,position,created_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)""", (name,category,status,next_step,description,repo_url,accent,idx,now,now))
