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

def stat_changes(db, label):
    """Each team's stats, and what its latest game changed (shown for 36 hours)."""
    db.execute("CREATE TABLE IF NOT EXISTS stat_now (league TEXT, team TEXT, stats TEXT, prev TEXT, changed TEXT, PRIMARY KEY (league, team))")
    try:
        rows = db.execute("SELECT team, stats FROM standing_stats WHERE league = ?", (label,)).fetchall()
    except sqlite3.OperationalError:
        return {}
    now, out = datetime.now(TZ), {}
    for team, text in rows:
        new = json.loads(text)
        row = db.execute("SELECT stats, prev, changed FROM stat_now WHERE league = ? AND team = ?", (label, team)).fetchone()
        stats, prev, changed = row or (text, "", "")
        games = lambda d: sum(d.get(k) or 0 for k in ("wins", "losses", "ties", "otLosses"))
        if row and games(new) > games(json.loads(stats)):
            prev, changed = stats, now.isoformat()
        db.execute("INSERT OR REPLACE INTO stat_now VALUES (?,?,?,?,?)", (label, team, text, prev, changed))
        delta = None
        if prev and changed > (now - timedelta(hours=36)).isoformat():
            before = json.loads(prev)
            delta = {k: round((v or 0) - (before.get(k) or 0), 3) for k, v in new.items() if isinstance(v, (int, float))}
        out[team] = (new, delta)
    return out

def add(db, out, label, zones, kind, logos, old):
    stats = stat_changes(db, label)
    groups, asof = {}, ""
    for group, rank, team, gp, wins, points, updated in db.execute(
            "SELECT group_name, team_rank, team_name, games_played, wins, points, last_updated "
            "FROM standings WHERE league_name = ? ORDER BY group_name, team_rank", (label,)):
        before = old.get((label, team))
        groups.setdefault(group, []).append([rank, team, gp, int(wins or 0), int(points or 0),
                                             before - rank if before else 0, logos.get((label, team), ("",))[0], *stats.get(team, (None, None))])
        asof = max(asof, (updated or "")[:10])
    if groups:
        out[label] = {"kind": kind, "zones": zones, "asof": asof, "groups": groups}

# leagues whose logo may not come with the games: Wikipedia article to take it from
WIKI = {"VNL Men": "FIVB Volleyball Men's Nations League", "VNL Women": "FIVB Volleyball Women's Nations League",
        "World Baseball Classic": "World Baseball Classic", "Golf": "Masters Tournament",
        "Champions League": "UEFA Champions League", "World Cup": "FIFA World Cup", "Gold Cup": "CONCACAF Gold Cup",
        "Concacaf Champions Cup": "CONCACAF Champions Cup", "Call of Duty": "Call of Duty League",
        "Valorant": "Valorant Champions Tour", "Rocket League": "Rocket League Championship Series"}

def wiki_logo(title):
    import requests
    try:
        reply = requests.get("https://en.wikipedia.org/w/api.php", timeout=20,
                             headers={"User-Agent": "SportsRadar/1.0 (https://github.com/EnriqueEspinal/sports-radar)"},
                             params={"action": "query", "format": "json", "redirects": 1, "titles": title,
                                     "prop": "pageimages", "piprop": "thumbnail|name", "pilicense": "any", "pithumbsize": 200})
        for page in reply.json()["query"]["pages"].values():
            name = page.get("pageimage", "").lower()
            if "logo" in name or name.endswith(".svg"):        # skip photos
                return page["thumbnail"]["source"]
        print("No logo found for", title)
    except Exception as error:
        print("Logo lookup failed:", title, error)
    return ""

def league_logos(db, logos):
    """Your own file in site/logos wins, then the data provider's logo, then Wikipedia."""
    db.execute("CREATE TABLE IF NOT EXISTS wiki_logos (league TEXT PRIMARY KEY, url TEXT, day TEXT)")
    out = {league: url for (league, team), (url, _) in logos.items() if not team}
    today = datetime.now(TZ).date().isoformat()
    for league, title in WIKI.items():
        if league in out and league not in ("Champions League",):
            continue
        row = db.execute("SELECT url, day FROM wiki_logos WHERE league = ?", (league,)).fetchone()
        if not row or (not row[0] and row[1] != today):
            row = (wiki_logo(title), today)
            db.execute("INSERT OR REPLACE INTO wiki_logos VALUES (?,?,?)", (league, *row))
        if row[0]:
            out[league] = row[0]
    db.commit()
    for file in (HERE / "site" / "logos").glob("*.*"):
        for league in list(WIKI) + list(out):
            if file.stem == league.lower().replace(" ", "-"):
                out[league] = "logos/" + file.name
    return out

SOCCER = {"MLS", "Premier League", "Champions League", "World Cup", "Gold Cup", "Concacaf Champions Cup"}

def apply_results(db, tables, games):
    """What each team's latest final changed, worked out from the score by that league's rules."""
    db.execute("CREATE TABLE IF NOT EXISTS game_gp (league TEXT, team TEXT, day TEXT, gp INTEGER, PRIMARY KEY (league, team, day))")
    rows = {(league, r[1]): r for league, t in tables.items() for group in t["groups"].values() for r in group if len(r) > 7}
    played = lambda s: sum((s or {}).get(k) or 0 for k in ("wins", "losses", "ties", "otLosses"))
    for g in sorted((g for g in games if "h" in g), key=lambda g: (g["d"], g["time"])):
        for me, other in ((0, 1), (1, 0)):
            name = g["h" if me == 0 else "a"]["n"]
            row = rows.get((g["l"], name))
            if not row or not row[7]:
                continue
            stats = row[7]
            if g["st"] == "upcoming":
                db.execute("INSERT OR REPLACE INTO game_gp VALUES (?,?,?,?)", (g["l"], name, g["d"], played(stats)))
            if g["st"] != "final" or None in g["sc"]:
                continue
            mine, theirs = int(g["sc"][me]), int(g["sc"][other])
            win, loss, tie = int(mine > theirs), int(mine < theirs), int(mine == theirs)
            change = {"gamesPlayed": 1, "wins": win, "losses": loss, "ties": tie}
            if g["l"] in SOCCER:
                change.update(points=3 * win + tie, pointDifferential=mine - theirs)
            elif g["l"] == "NHL":
                detail = db.execute("SELECT detail FROM game_detail WHERE league=? AND day=? AND home=?",
                                    (g["l"], g["d"], g["h"]["n"])).fetchone()
                extra = int(bool(loss and detail and ("OT" in (detail[0] or "") or "SO" in (detail[0] or ""))))
                change.update(losses=loss - extra, otLosses=extra, points=2 * win + extra)
            saved = db.execute("SELECT gp FROM game_gp WHERE league=? AND team=? AND day=?", (g["l"], name, g["d"])).fetchone()
            pending = bool(saved) and played(stats) <= saved[0]      # ESPN's table doesn't include this game yet
            w, n = stats.get("wins") or 0, played(stats)
            if "winPercent" in stats:
                if pending and n:
                    change["winPercent"] = round((w + win) / (n + 1) - w / n, 3)
                elif n > 1:
                    change["winPercent"] = round(w / n - (w - win) / (n - 1), 3)
            if pending:
                change["pending"] = 1
            row[8] = {**(row[8] or {}), **change}

def export(days=14):
    now = datetime.now(TZ)
    today = now.date()
    first, last = today.isoformat(), (today + timedelta(days=days)).isoformat()
    db = sqlite3.connect(HERE / "sports_radar.db")

    ranks = {(l, t): (r, g) for l, t, r, g in db.execute("SELECT league_name, team_name, team_rank, group_name FROM standings")}
    # remember each team's rank; when it changes (after results) show the arrow for 36 hours
    db.execute("CREATE TABLE IF NOT EXISTS rank_now (league TEXT, team TEXT, rank INTEGER, prev INTEGER, changed TEXT, PRIMARY KEY (league, team))")
    for (league, name), (rank, _) in ranks.items():
        row = db.execute("SELECT rank FROM rank_now WHERE league = ? AND team = ?", (league, name)).fetchone()
        if not row:
            db.execute("INSERT INTO rank_now VALUES (?,?,?,?,'')", (league, name, rank, rank))
        elif row[0] != rank:
            db.execute("UPDATE rank_now SET prev = rank, rank = ?, changed = ? WHERE league = ? AND team = ?",
                       (rank, now.isoformat(), league, name))
    db.commit()
    recent = (now - timedelta(hours=36)).isoformat()
    old = {(l, t): p for l, t, p in db.execute("SELECT league, team, prev FROM rank_now WHERE changed > ?", (recent,))}
    try:
        scores = {(r[0], r[1], r[2], r[3]): r[4:] for r in db.execute("SELECT * FROM game_scores")}
    except sqlite3.OperationalError:
        scores = {}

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
                "move": before - rank if before and rank else (0 if rank else None)}

    games = []
    db.execute("CREATE TABLE IF NOT EXISTS game_ranks (league TEXT, day TEXT, home TEXT, away TEXT, hr INTEGER, ar INTEGER, PRIMARY KEY (league, day, home, away))")
    for league, date, time, home, away, score, reason, provider, status in db.execute(
            "SELECT league_name, event_date, MIN(event_time), home_team, away_team, MAX(importance_score), "
            "MAX(importance_reason), MAX(provider), MAX(event_status) FROM upcoming_events WHERE event_date BETWEEN ? AND ? "
            "GROUP BY league_name, event_date, home_team, away_team", ((today - timedelta(days=1)).isoformat(), last)):
        games.append({"small": league in w.SMALL, "l": league, "d": date, "time": time or "", "s": score or 0, "vs": provider == "PandaScore",
                      "why": reason.split(" - ", 1)[1] if reason and " - " in reason else "",
                      "st": {"in": "live", "post": "final", "pre": "upcoming"}.get(scores.get((league, date, home, away), (0, 0, ""))[2]) or w.status_of(status),
                      "sc": list(scores.get((league, date, home, away), (None, None))[:2]), "h": team(league, home, reason), "a": team(league, away, reason)})
    golf = w.golf_today()          # in progress or just finished, with leaderboard and movement
    shown = {g["name"] for g in golf}
    # save ranks before each game; after the final, the arrow compares against them
    for g in games:
        key = (g["l"], g["d"], g["h"]["n"], g["a"]["n"])
        if g["st"] == "upcoming":
            db.execute("INSERT OR REPLACE INTO game_ranks VALUES (?,?,?,?,?,?)", (*key, g["h"]["rank"], g["a"]["rank"]))
        elif g["st"] == "final":
            saved = db.execute("SELECT hr, ar FROM game_ranks WHERE league=? AND day=? AND home=? AND away=?", key).fetchone()
            for t, before in zip((g["h"], g["a"]), saved or (None, None)):
                if before and t["rank"]:
                    t["move"] = before - t["rank"]
    db.commit()
    try:
        for tour, name, start, score, label in db.execute(
                "SELECT tour, name, start_date, importance_score, importance_reason FROM golf_events "
                "WHERE start_date > ? AND start_date <= ? ORDER BY start_date", (first, last)):
            if name not in shown:
                golf.append({"name": name, "s": score, "tag": f"{tour.upper()} · {label}", "start": start, "rows": []})
    except sqlite3.OperationalError:
        pass
    tables = standings(db, logos, old)
    crests = league_logos(db, logos)
    apply_results(db, tables, games)
    try:
        import esports_standings
        tables.update(esports_standings.collect(db))
    except Exception as error:          # esports tables must never stop the build
        print("Esports tables failed:", error)
    import cdl_seed
    season = cdl_seed.table(db, logos)
    es = tables.setdefault("Call of Duty", {**season, "groups": {}})
    es["groups"] = {**season["groups"], **es["groups"]}
    standing = cdl_seed.ranks(db)
    for g in games:
        if g.get("l") == "Call of Duty":
            for side in ("h", "a"):
                g[side]["rank"] = standing.get(g[side]["n"], (None,))[0]
    db.commit()
    db.close()
    (HERE / "site" / "upcoming.json").write_text(json.dumps({"today": first, "updated": w.clock(now.strftime("%H:%M")), "golf": golf, "standings": tables, "leagueLogos": crests, "games": games}))
