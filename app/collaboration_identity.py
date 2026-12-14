"""Read verified OAuth grant identities without trusting client-supplied IDs.

The workspace and MCP origin must share the same private OAuth SQLite file.
This module never writes OAuth state or returns raw bearer/refresh tokens.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException, Request


def enabled():
    return os.getenv("DAYLIGHT_COLLABORATION_ENABLED", "").lower() == "true"


def require_enabled():
    if not enabled():
        raise HTTPException(404, "Collaboration MCP is disabled")


def require_oauth_write():
    if os.getenv("DAYLIGHT_MCP_OAUTH_ALLOW_WRITE", "").casefold() != "true":
        raise HTTPException(403, "OAuth writes are disabled")


@contextmanager
def oauth_state():
    path = os.getenv("DAYLIGHT_MCP_OAUTH_DB", "")
    issuer = os.getenv("DAYLIGHT_MCP_OAUTH_ORIGIN", "")
    if not path or not issuer.startswith("https://"):
        raise HTTPException(503, "Collaboration OAuth is not configured")
    db = None
    try:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        origin = db.execute("SELECT origin FROM settings").fetchone()
        if not origin or origin["origin"] != issuer:
            raise HTTPException(503, "OAuth issuer mismatch")
        yield db, issuer
    except sqlite3.Error:
        raise HTTPException(503, "OAuth state unavailable") from None
    finally:
        if db is not None:
            db.close()


def verified_grant(request: Request, *, write=False):
    require_enabled()
    values = request.headers.getlist("authorization")
    raw = values[0] if len(values) == 1 else ""
    if not re.fullmatch(r"Bearer dla_[A-Za-z0-9_-]{43}", raw):
        raise HTTPException(401, "OAuth bearer required")
    token_hash = hashlib.sha256(raw[7:].encode()).hexdigest()
    with oauth_state() as (db, issuer):
        row = db.execute("""SELECT family,data FROM credentials
            WHERE hash=? AND kind='access' AND expires>?""", (token_hash, time.time())).fetchone()
        if not row or not row["family"]:
            raise HTTPException(401, "OAuth grant unavailable")
        data = json.loads(row["data"])
        scopes = set(data.get("scopes", []))
        if data.get("resource") != issuer + "/mcp" or "collaboration.read" not in scopes:
            raise HTTPException(403, "Collaboration scope required")
        if write:
            require_oauth_write()
            if "collaboration.write" not in scopes:
                raise HTTPException(403, "Collaboration write scope required")
        return issuer, row["family"]


def available_families():
    """Owner-only list of live grant families for explicit member binding."""
    with oauth_state() as (db, issuer):
        rows = db.execute("""SELECT family,client,expires,data FROM credentials
            WHERE kind IN ('access','refresh') AND family IS NOT NULL AND expires>?
            ORDER BY expires DESC LIMIT 500""", (time.time(),)).fetchall()
        found = {}
        for row in rows:
            data = json.loads(row["data"])
            if (data.get("resource") == issuer + "/mcp"
                    and "collaboration.read" in data.get("scopes", [])):
                found.setdefault(row["family"], {"family": row["family"],
                    "client": row["client"], "expires": row["expires"],
                    "scopes": data.get("scopes", [])})
        return issuer, list(found.values())


def family_active(issuer, family, *, write=False):
    with oauth_state() as (db, current):
        if issuer != current:
            return False
        for row in db.execute("""SELECT data FROM credentials WHERE family=?
            AND kind IN ('access','refresh') AND expires>?""", (family, time.time())):
            data = json.loads(row[0])
            scopes = set(data.get("scopes", []))
            if (data.get("resource") == issuer + "/mcp"
                    and "collaboration.read" in scopes
                    and (not write or "collaboration.write" in scopes)):
                return True
        return False
