"""Esports tables from PandaScore, one per current or recent tournament stage."""
import json, os
from datetime import datetime, timedelta, timezone
import cdl_seed
import esports_collector as ec

# only this season's events; older tables are ignored
SEASON_START = {"Valorant": "2026-11-01", "Call of Duty": "2026-12-01", "Rocket League": "2026-12-01"}

def tournaments(path, label):
    """Tournaments that are running or still to come, plus the past matches (for season points)."""
    found, history = {}, []
    now = datetime.now(timezone.utc)
    over = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stale = (now - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for kind, sort in (("running", "begin_at"), ("upcoming", "begin_at"), ("past", "-begin_at")):
        _, matches = ec.api(f"{path}/matches/{kind}", per_page=100, sort=sort)
        matches = matches if isinstance(matches, list) else []
        if kind == "past":
            history = matches
        for m in matches:
            t, serie, league = (m.get(k) or {} for k in ("tournament", "serie", "league"))
            begin, end = t.get("begin_at") or "", t.get("end_at")
            current = begin >= SEASON_START[label] and (end >= over if end else begin >= stale)
            if t.get("id") and current and str(t.get("tier") or serie.get("tier") or "").lower() in ("s", "a", "b", ""):
                name = " · ".join(x for x in (league.get("name"), serie.get("full_name"), t.get("name")) if x)
                found.setdefault(t["id"], name)
    return found, history

def collect(db):
    if not os.getenv("PANDASCORE_TOKEN"):
        return {}
    db.execute("CREATE TABLE IF NOT EXISTS es_state (tid INTEGER, team TEXT, now TEXT, prev TEXT, changed TEXT, PRIMARY KEY (tid, team))")
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(hours=36)).isoformat()
    out = {}
    for cfg in ec.GAMES.values():
        groups = {}
        for path in cfg["paths"]:
            found, history = tournaments(path, cfg["label"])
            if not found and not history:
                continue
            if cfg["label"] == "Call of Duty":
                cdl_seed.record(db, history)
            for tid, name in list(found.items())[:12]:
                status, data = ec.api(f"tournaments/{tid}/standings", per_page=50)
                if not isinstance(data, list) or not data:
                    print(f"  no table: {name} (HTTP {status})")
                    continue
                rows = []
                for entry in data:
                    team = entry.get("team") or entry.get("opponent") or {}
                    if not team.get("name"):
                        continue
                    new = {k: entry[k] for k in ("wins", "losses", "ties", "points") if entry.get(k) is not None}
                    new["rank"] = entry.get("rank") or len(rows) + 1
                    old = db.execute("SELECT now, prev, changed FROM es_state WHERE tid=? AND team=?", (tid, team["name"])).fetchone()
                    text, prev, changed = json.dumps(new), "", ""
                    if old:
                        prev, changed = old[1], old[2]
                        if old[0] != text:
                            prev, changed = old[0], now.isoformat()
                    db.execute("INSERT OR REPLACE INTO es_state VALUES (?,?,?,?,?)", (tid, team["name"], text, prev, changed))
                    delta, move = None, 0
                    if prev and changed > recent:
                        before = json.loads(prev)
                        delta = {k: v - before.get(k, 0) for k, v in new.items() if k != "rank"}
                        move = before.get("rank", new["rank"]) - new["rank"]
                    rows.append([new["rank"], team["name"], 0, new.get("wins", 0), new.get("points", 0),
                                 move, team.get("image_url") or "", new, delta])
                if rows:
                    print(f"  table: {name}, {len(rows)} teams, fields {sorted(data[0])}")
                    groups[name] = sorted(rows, key=lambda r: r[0])
            break
        print(f"{cfg['label']}: {len(groups)} tables")
        if groups:
            out[cfg["label"]] = {"kind": "esport", "zones": [], "asof": "", "groups": groups}
    db.commit()
    return out
