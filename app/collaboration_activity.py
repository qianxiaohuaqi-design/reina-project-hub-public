"""Factual member audit reports, distinct from authored weekly narratives."""
from datetime import date,timedelta
from fastapi import HTTPException
from app.engagement import on_day

def summarize_activity(db, member, start, end):
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first.isoformat() != start or last.isoformat() != end or first > last or (last-first).days > 366 or first.year<1900 or last.year>9998:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Use a valid date range of at most 367 days") from None
    days = {(first+timedelta(days=i)).isoformat():0 for i in range((last-first).days+1)}
    counts = {}
    for row in db.execute("""SELECT action,created_at FROM ai_collab_audit
        WHERE actor=? AND outcome='applied' AND created_at>=? AND created_at<?""",
        (member,(first-timedelta(days=1)).isoformat(),(last+timedelta(days=2)).isoformat())):
        day = on_day(row["created_at"])
        if day in days:
            days[day]+=1
            counts[row["action"]]=counts.get(row["action"],0)+1
    return {"member_id":member,"start":start,"end":end,"total":sum(days.values()),
            "days":[{"day":day,"count":count} for day,count in days.items()],
            "actions":[{"action":action,"count":count} for action,count in sorted(counts.items())],
            "source":"Actual applied collaboration audit events; not hours or project completion."}


def own_audit(db,member):
    return {"items":[dict(r) for r in db.execute("""SELECT action,target,outcome,created_at
        FROM ai_collab_audit WHERE actor=? AND outcome='applied' ORDER BY id DESC LIMIT 200""",(member,))],
        "note":"Actual collaboration operations only; legacy activity not included."}
