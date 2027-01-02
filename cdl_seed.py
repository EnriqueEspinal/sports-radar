"""Call of Duty League season standings (CDL Points).
Starts from the 2027 Kickoff Classic placings, then adds 10 points for every qualifier match win."""
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

KICKOFF = {"FaZe Vegas": 30, "Paris Gentle Mates": 25, "Toronto KOI": 20, "OpTic Texas": 15,
           "Houston Empire": 10, "M80 Boston": 10, "Vancouver Surge": 5, "Los Angeles Thieves": 5}
PLACEMENT = {}       # add Minor and Major placing points here after each event: {"FaZe Vegas": 30, ...}
CHAMPS_2026 = {"FaZe Vegas", "OpTic Texas"}
DB = Path(__file__).parent / "sports_radar.db"

def record(db, matches):
    """Remember finished qualifier matches, and every team that plays in them."""
    db.execute("CREATE TABLE IF NOT EXISTS cdl_matches (id INTEGER PRIMARY KEY, a TEXT, b TEXT, winner TEXT, at TEXT)")
    for m in matches:
        names = [(o.get("opponent") or {}).get("name") for o in m.get("opponents") or []]
        where = " ".join(str((m.get(k) or {}).get(f) or "") for k, f in (("serie", "full_name"), ("tournament", "name")))
        when = m.get("end_at") or m.get("scheduled_at") or ""
        if "qualifier" in where.lower() and len(names) == 2 and all(names) and when >= "2026-12-14":
            db.execute("INSERT OR REPLACE INTO cdl_matches VALUES (?,?,?,?,?)",
                       (m["id"], *names, (m.get("winner") or {}).get("name"), when))

def _matches(db):
    try:
        return db.execute("SELECT a, b, winner, at FROM cdl_matches ORDER BY at").fetchall()
    except sqlite3.OperationalError:
        return []

def _standing(matches):
    points = {t: KICKOFF.get(t, 0) + PLACEMENT.get(t, 0) for t in {*KICKOFF, *PLACEMENT}}
    for a, b, winner, _ in matches:
        for team in (a, b):
            points[team] = points.get(team, 0) + (10 if team == winner else 0)
    order = sorted(points, key=lambda t: (-points[t], t))
    return {t: (1 + sum(points[o] > points[t] for o in order), points[t]) for t in order}

def ranks(db=None):
    own = db is None
    db = db or sqlite3.connect(DB)
    out = _standing(_matches(db))
    if own:
        db.close()
    return out

def bonus(a, b):
    """(score change, note) for a Call of Duty match, using the current standings."""
    table = ranks()
    if a not in table and b not in table:
        return (-5, "") if "TBD" not in (a, b) else (0, "")
    change = sum(max(0, 9 - table[t][0]) for t in (a, b) if t in table) - 5
    if {a, b} == CHAMPS_2026:
        return change + 4, "2026 Champs final rematch"
    top = all(t in table and table[t][0] <= 4 for t in (a, b))
    return change, "top four clash" if top else ""

def table(db, logos):
    matches = _matches(db)
    cut = (datetime.now(timezone.utc) - timedelta(hours=36)).strftime("%Y-%m-%dT%H:%M:%SZ")
    now, before = _standing(matches), _standing([m for m in matches if m[3] < cut])
    latest = {}
    for a, b, winner, at in matches:
        if at >= cut and winner:
            for team in (a, b):
                latest[team] = {"wins": int(team == winner), "losses": int(team != winner), "points": 10 if team == winner else 0}
    rows = [[rank, team, 0, 0, pts, before[team][0] - rank if team in before else 0,
             logos.get(("Call of Duty", team), ("",))[0], {"points": pts}, latest.get(team)]
            for team, (rank, pts) in now.items()]
    return {"kind": "esport", "zones": [], "asof": "", "groups": {"Season standings · CDL Points": rows}}
