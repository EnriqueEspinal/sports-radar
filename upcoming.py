"""Write site/upcoming.json: the next 14 days with importance, current ranks and rank movement."""
import json, re, sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).parent
TZ = ZoneInfo("America/Chicago")

def export(days=14):
    now = datetime.now(TZ)
    today = now.date()
    first, last = today.isoformat(), (today + timedelta(days=days)).isoformat()
    db = sqlite3.connect(HERE / "sports_radar.db")

    # one rank snapshot per day, so movement can be shown
    db.execute("CREATE TABLE IF NOT EXISTS rank_history (day TEXT, league TEXT, team TEXT, rank INTEGER, PRIMARY KEY (day, league, team))")
    db.execute("INSERT OR REPLACE INTO rank_history SELECT ?, league_name, team_name, team_rank FROM standings", (first,))
    db.execute("DELETE FROM rank_history WHERE day < ?", ((today - timedelta(days=30)).isoformat(),))
    db.commit()
    ranks = {(l, t): (r, g) for l, t, r, g in db.execute("SELECT league_name, team_name, team_rank, group_name FROM standings")}
    old = {}   # newest snapshot that is a week old; until then, the oldest one there is
    week = (today - timedelta(days=7)).isoformat()
    rows = db.execute("SELECT day, league, team, rank FROM rank_history WHERE day < ? ORDER BY day", (first,)).fetchall()
    for day, league, team, rank in rows:
        if (league, team) not in old or day <= week:
            old[(league, team)] = rank

    def team(league, name, reason):
        rank, group = ranks.get((league, name), (None, ""))
        if rank is None:          # college polls are only recorded in the reason text
            found = re.search(r"#(\d+) " + re.escape(name), reason or "")
            rank = int(found.group(1)) if found else None
        before = old.get((league, name))
        return {"n": name, "rank": rank, "group": group if group != league else "",
                "move": before - rank if before and rank else 0}

    games = []
    for league, date, time, home, away, score, reason, provider in db.execute(
            "SELECT league_name, event_date, MIN(event_time), home_team, away_team, MAX(importance_score), "
            "MAX(importance_reason), MAX(provider) FROM upcoming_events WHERE event_date BETWEEN ? AND ? "
            "GROUP BY league_name, event_date, home_team, away_team", (first, last)):
        games.append({"l": league, "d": date, "time": time or "", "s": score or 0, "vs": provider == "PandaScore",
                      "why": reason.split(" - ", 1)[1] if reason and " - " in reason else "",
                      "h": team(league, home, reason), "a": team(league, away, reason)})
    try:
        for name, start, score, label in db.execute(
                "SELECT name, start_date, importance_score, importance_reason FROM golf_events "
                "WHERE start_date BETWEEN ? AND ? AND importance_score >= 55", (first, last)):
            games.append({"l": "Golf", "d": start, "time": "", "s": score, "why": label, "event": name})
    except sqlite3.OperationalError:
        pass
    db.close()
    (HERE / "site" / "upcoming.json").write_text(json.dumps({"today": first, "games": games}))
