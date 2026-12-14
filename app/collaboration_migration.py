"""Explicit, non-destructive copy of legacy human journal entries.

The existing calendar remains the source of truth for historical entries.
This is a one-time per-record import, not a bidirectional synchronization.
No source rows, new-board edits, or tombstones are overwritten.
"""
import json
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException

from app import collaboration_records as records
from app.storage import utcnow


def candidates(db):
    out = []
    for row in db.execute("SELECT day,mood,stickers,note,updated_at FROM daily_notes ORDER BY day"):
        day = row["day"]
        data = []
        if row["mood"]:
            data.append(("daily.mood", "心情", row["mood"], "mood"))
        if row["note"]:
            data.append(("daily.note", "备注", row["note"], "note"))
        for index, sticker in enumerate(json.loads(row["stickers"])):
            data.append(("daily.sticker", sticker, "", f"sticker:{index}"))
        for kind, title, body, slot in data:
            rid = str(uuid5(NAMESPACE_URL, f"daylight:legacy-journal:{day}:{slot}"))
            if db.execute("SELECT 1 FROM ai_collab_records WHERE id=?", (rid,)).fetchone():
                state = "already_imported"
            elif kind in ("daily.mood", "daily.note") and db.execute(
                "SELECT 1 FROM ai_collab_records WHERE kind=? AND owner='human' AND day=?",
                (kind,day)).fetchone():
                state = "conflict"
            else:
                state = "ready"
            out.append({"id":rid,"day":day,"kind":kind,"title":title,"text":body,
                        "updated_at":row["updated_at"],"state":state})
    return out


def preview(db):
    items = candidates(db)
    counts = {state:sum(x["state"]==state for x in items)
              for state in ("ready","already_imported","conflict")}
    return counts | {"fingerprint":records.digest(items),
        "source":"Legacy human journal: mood, stickers and notes only",
        "warning":"This copies data into human-owned records. Current AI policies may grant access to those records."}


def import_journal(db, fingerprint):
    expected = preview(db)
    if fingerprint != expected["fingerprint"]:
        raise HTTPException(409,"Legacy journal or target records changed; preview again")
    now=utcnow()
    count=0
    for item in candidates(db):
        if item["state"]!="ready":
            continue
        content=records.Content(title=item["title"],text=item["text"])
        db.execute("""INSERT INTO ai_collab_records
            (id,kind,owner,day,content,version,created_by,updated_by,created_at,updated_at)
            VALUES(?,?,'human',?,?,1,'human','human',?,?)""",
            (item["id"],item["kind"],item["day"],records.canonical(content.model_dump()),
             item["updated_at"],now))
        count+=1
    records.audit(db,"human","legacy.journal.import","human", "applied")
    return {"imported":count,"conflicts":expected["conflict"],
            "already_imported":expected["already_imported"]}
