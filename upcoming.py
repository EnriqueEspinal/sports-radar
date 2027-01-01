"""Write site/upcoming.json: the next 14 days with importance, current ranks and rank movement."""
import json, re, sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).parent
TZ = ZoneInfo("America/Chicago")

def standings(db, logos, old):
    """Tables for every league that has one, with the zones our scoring cares about."""
    import importance as im, league_rules
    out = {}
    for key, value in im.LEAGUES.items():
        label, zones, kind = value[0], [], ""
        if key in im.RULES:
            rule = league_rules.rules_for(key)
            zones, kind = [[a, b, n] for a, b, w, n in league_rules.zones_of(rule)], rule["metric"]
        elif key in im.TOURNAMENT_RULES:
            zones, kind = [[1, im.TOURNAMENT_RULES[key]["advance"], "advance"]], "points"
        if key in im.POLL_RULES:
            try:
                rows = [[r, t, 0, 0, 0, 0, logos.get((label, t), ("",))[0]] for t, r in im.collect_poll(key).items()]
            except Exception as error:
                print("Poll failed:", error)
                rows = []
            if rows:
                out[label] = {"kind": "poll", "zones": [[a, b, "playoff"] for a, b in im.POLL_RULES[key]["zones"]],
                              "asof": "", "groups": {"Top 25": sorted(rows)}}
            continue
        add(db, out, label, zones, kind, logos, old)
    for rule in im.EXTERNAL_RULES.values():
        add(db, out, rule["label"], [[a, b, n] for a, b, w, n in rule["zones"]], "winloss", logos, old)
    return out

def add(db, out, label, zones, kind, logos, old):
    groups, asof = {}, ""
    for group, rank, team, gp, wins, points, updated in db.execute(
            "SELECT group_name, team_rank, team_name, games_played, wins, points, last_updated "
            "FROM standings WHERE league_name = ? ORDER BY group_name, team_rank", (label,)):
        before = old.get((label, team))
        groups.setdefault(group, []).append([rank, team, gp, int(wins or 0), int(points or 0),
                                             before - rank if before else 0, logos.get((label, team), ("",))[0]])
        asof = max(asof, (updated or "")[:10])
    if groups:
        out[label] = {"kind": kind, "zones": zones, "asof": asof, "groups": groups}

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

    import widget_app as w
    try:
        logos = {(l, t): (u, a) for l, t, u, a in db.execute("SELECT * FROM team_logos")}
    except sqlite3.OperationalError:
        logos = {}

    def team(league, name, reason):
        rank, group = ranks.get((league, name), (None, ""))
        if rank is None:          # college polls are only recorded in the reason text
            found = re.search(r"#(\d+) " + re.escape(name), reason or "")
            rank = int(found.group(1)) if found else None
        before = old.get((league, name))
        logo, abbr = logos.get((league, name), ("", ""))
        return {"logo": logo or "", "abbr": abbr or "", "n": name, "rank": rank, "group": group if group != league else "",
                "move": before - rank if before and rank else 0}

    games = []
    for league, date, time, home, away, score, reason, provider, status in db.execute(
            "SELECT league_name, event_date, MIN(event_time), home_team, away_team, MAX(importance_score), "
            "MAX(importance_reason), MAX(provider), MAX(event_status) FROM upcoming_events WHERE event_date BETWEEN ? AND ? "
            "GROUP BY league_name, event_date, home_team, away_team", (first, last)):
        games.append({"small": league in w.SMALL, "l": league, "d": date, "time": time or "", "s": score or 0, "vs": provider == "PandaScore",
                      "why": reason.split(" - ", 1)[1] if reason and " - " in reason else "",
                      "st": w.status_of(status), "h": team(league, home, reason), "a": team(league, away, reason)})
    golf = w.golf_today()          # in progress or just finished, with leaderboard and movement
    shown = {g["name"] for g in golf}
    try:
        for tour, name, start, score, label in db.execute(
                "SELECT tour, name, start_date, importance_score, importance_reason FROM golf_events "
                "WHERE start_date > ? AND start_date <= ? ORDER BY start_date", (first, last)):
            if name not in shown:
                golf.append({"name": name, "s": score, "tag": f"{tour.upper()} · {label}", "start": start, "rows": []})
    except sqlite3.OperationalError:
        pass
    tables = standings(db, logos, old)
    db.close()
    (HERE / "site" / "upcoming.json").write_text(json.dumps({"today": first, "updated": w.clock(now.strftime("%H:%M")), "golf": golf, "standings": tables, "leagueLogos": {l: u for (l, t), (u, a) in logos.items() if not t}, "games": games}))
