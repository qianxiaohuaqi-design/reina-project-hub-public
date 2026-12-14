"""Member policy persistence and decision logic. Mutations are trusted server operations."""
import sqlite3
from dataclasses import dataclass
from uuid import uuid4

ACTIONS = {
    "project": "list read create update reorder archive delete",
    "task": "list read create update complete delete",
    "milestone": "list read create update complete delete",
    "feature": "list read create_draft update_draft submit_review update_status unlink_milestone delete",
    "activity": "list read record summary",
    "studio.file": "list search read create update move rename delete import export convert restore",
    "studio.directory": "list read create update move rename delete restore",
    "studio.trash": "list",
    "studio.backup": "export import",
    "studio.attachment": "list read create delete",
    "studio.version": "list read restore",
    "daily.goal": "list read create update complete delete",
    "daily.calendar": "list read create update delete",
    "daily.mood": "read write delete",
    "daily.sticker": "list create update delete",
    "daily.note": "read write delete",
    "daily.heatmap": "read",
    "shared.goal": "list read create update complete delete",
    "shared.calendar": "list read create update delete",
    "shared.message": "list read create update delete",
    "shared.memory": "list read create update delete",
    "shared.focus": "list read create update delete",
    "shared.report": "list read create update delete",
    "audit": "read_own",
}
CAPABILITIES = frozenset(f"{group}.{action}" for group, actions in ACTIONS.items()
                         for action in actions.split())
MODES = frozenset({"deny", "approval", "direct"})


@dataclass(frozen=True)
class Resource:
    """Resolved by the backend, never from AI-supplied ownership or ancestry."""
    key: str
    owner: str
    ancestors: tuple[str, ...] = ()


def initialize(db: sqlite3.Connection):
    # Individual statements preserve the caller's transaction boundary.
    for sql in (
        """CREATE TABLE IF NOT EXISTS ai_collab_members (
            id TEXT PRIMARY KEY, name TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
            daily_enabled INTEGER NOT NULL DEFAULT 0 CHECK(daily_enabled IN (0,1)),
            revision INTEGER NOT NULL DEFAULT 0
        )""",
        """CREATE TABLE IF NOT EXISTS ai_collab_bindings (
            issuer TEXT NOT NULL, family TEXT NOT NULL,
            member_id TEXT NOT NULL REFERENCES ai_collab_members(id),
            revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)),
            PRIMARY KEY(issuer, family)
        )""",
        """CREATE TABLE IF NOT EXISTS ai_collab_rules (
            member_id TEXT NOT NULL REFERENCES ai_collab_members(id),
            capability TEXT NOT NULL, scope TEXT NOT NULL,
            mode TEXT NOT NULL CHECK(mode IN ('deny','approval','direct')),
            PRIMARY KEY(member_id, capability, scope)
        )""",
    ):
        db.execute(sql)
    columns={r[1] for r in db.execute("PRAGMA table_info(ai_collab_members)")}
    if "avatar" not in columns:
        db.execute("ALTER TABLE ai_collab_members ADD COLUMN avatar TEXT NOT NULL DEFAULT 'AI'")
    if "accent" not in columns:
        db.execute("ALTER TABLE ai_collab_members ADD COLUMN accent TEXT NOT NULL DEFAULT '#B59AD3'")


def create_member(db, name):
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise ValueError("invalid member name")
    member_id = str(uuid4())
    db.execute("INSERT INTO ai_collab_members(id,name) VALUES(?,?)", (member_id, name))
    return member_id


def bind_family(db, member_id, issuer, family):
    """Bind a verified OAuth grant family, not a model name or client_id.

    The caller must obtain issuer/family from trusted OAuth state after
    explicit human approval. A revoked or already-bound family cannot
    be reassigned; a new connection needs a new family.
    """
    if not issuer or not family:
        raise ValueError("missing grant identity")
    if db.execute("SELECT 1 FROM ai_collab_members WHERE id=?", (member_id,)).fetchone() is None:
        raise ValueError("unknown member")
    db.execute("INSERT INTO ai_collab_bindings(issuer,family,member_id) VALUES(?,?,?)",
               (issuer, family, member_id))


def revoke_family(db, issuer, family):
    db.execute("UPDATE ai_collab_bindings SET revoked=1 WHERE issuer=? AND family=?",
               (issuer, family))


def resolve_member(db, issuer, family):
    row = db.execute("""SELECT m.id FROM ai_collab_members m
        JOIN ai_collab_bindings b ON b.member_id=m.id
        WHERE b.issuer=? AND b.family=? AND b.revoked=0 AND m.enabled=1""",
        (issuer, family)).fetchone()
    return row[0] if row else None


def replace_policy(db, member_id, expected_revision, *, enabled, daily_enabled, rules):
    """Atomically replace policy inside caller's write transaction.

    Validates all rules before changing anything. Revision comparison
    prevents stale UI saves. The caller commits/rolls back the transaction.
    """
    if not db.in_transaction:
        raise RuntimeError("policy replacement requires a write transaction")
    if type(enabled) is not bool or type(daily_enabled) is not bool:
        raise ValueError("invalid switches")
    checked = []
    seen = set()
    for capability, scope, mode in rules:
        if (capability not in CAPABILITIES or mode not in MODES
                or not isinstance(scope, str) or not scope or len(scope) > 200
                or (capability, scope) in seen):
            raise ValueError("invalid or duplicate permission")
        seen.add((capability, scope))
        checked.append((member_id, capability, scope, mode))
    result = db.execute("""UPDATE ai_collab_members
        SET enabled=?,daily_enabled=?,revision=revision+1
        WHERE id=? AND revision=?""",
        (int(enabled), int(daily_enabled), member_id, expected_revision))
    if result.rowcount != 1:
        raise ValueError("unknown member or stale policy revision")
    db.execute("DELETE FROM ai_collab_rules WHERE member_id=?", (member_id,))
    db.executemany("INSERT INTO ai_collab_rules VALUES(?,?,?,?)", checked)
    return expected_revision + 1


def decision(db, issuer, family, capability, resources):
    """Return the effective mode; no action is executed by this function.

    Caller must use verified grant identity and server-resolved resources,
    and enforce in the same transaction as the business action.
    """
    member_id = resolve_member(db, issuer, family)
    if member_id is None or capability not in CAPABILITIES:
        return "deny"
    resources = tuple(resources)
    if not resources:
        return "deny"
    daily_enabled = db.execute("SELECT daily_enabled FROM ai_collab_members WHERE id=?",
                               (member_id,)).fetchone()[0]
    if capability.startswith("daily.") and not daily_enabled and any(
            resource.owner == member_id for resource in resources):
        return "deny"
    rows = db.execute("SELECT scope,mode FROM ai_collab_rules WHERE member_id=? AND capability=?",
                      (member_id, capability)).fetchall()
    result = "direct"
    for resource in resources:
        if not resource.key or not resource.owner:
            return "deny"
        scopes = {resource.key, *resource.ancestors} - {"*", "self"}
        scopes.add("*")
        if resource.owner == member_id:
            scopes.add("self")
        matched = {mode for scope, mode in rows if scope in scopes}
        if not matched or "deny" in matched:
            return "deny"
        if "approval" in matched:
            result = "approval"
    return result
