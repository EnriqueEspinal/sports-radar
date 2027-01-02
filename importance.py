import csv
import json
import re
import sqlite3
import unicodedata
import requests

from pathlib import Path

import esports_scoring as esports
import league_rules
import postseason
import race

from datetime import datetime, timezone

from espn_collector import LEAGUES, ENABLED, DATABASE, TIMEZONE, BASE

# Standings live under /apis/v2, not /apis/site/v2
STANDINGS_BASE = "https://site.web.api.espn.com/apis/v2/sports"

# ---------------------------------------------------------------------------
# How scoring works
#   A team has "stake" 1.0 when its current rank is inside a zone that matters
#   (a playoff spot, a Champions League spot, a relegation fight...). Teams
#   just outside a zone are "chasing" and get partial stake that fades to 0.
#   Every league has its own zones, so each one is judged on its own cutoff.
# ---------------------------------------------------------------------------

# games  = season length
# sort   = stat used to rank teams
# zones  = (first rank, last rank) ranges where every game matters
# noun   = wording used in the importance_reason text
RULES = league_rules.RULES      # edit league_rules.py when a league changes its rules

POLL_RULES = {
    "NCAAF": {"zones": [(1, 12)], "noun": "playoff", "weights": (0.45, 0.20, 0.35),
              "start": None},
    "NCAAB": {"zones": [],        "noun": "tournament", "weights": (0.60, 0.40, 0.00),
              "start": (11, 1), "days": 140},
}

# Leagues whose games and standings come from another provider (vnl_collector.py
# fills the same tables). The label must match the one in that collector.
#   zones          ranks where every game matters (VNL: top 8 reach the knockout finals)
#   knockout_base  base score once the knockout rounds start (round bump is added on top)
EXTERNAL_RULES = {
    "VNL_M": {"label": "VNL Men",   "games": 12, "metric": "winloss", "unit": 2,
              "zones": [(1, 8, 1.0, "finals")], "noun": "finals", "knockout_base": 70},
    "VNL_W": {"label": "VNL Women", "games": 12, "metric": "winloss", "unit": 2,
              "zones": [(1, 8, 1.0, "finals")], "noun": "finals", "knockout_base": 70},
}
KNOCKOUT_STAGES = ("r16", "quarterfinal", "semifinal", "third", "final")

# Tournaments (no season-long standings). Score = round + team strength + group stakes:
#   base     importance of the event at its group stage; the round adds a bump
#   ranking  which list in rankings.csv rates the teams (None = skip that layer)
#   scale    ranks beyond this count as "no strength" (a rank-1 team gets full credit)
#   advance  how many teams per group move on (group games only)
#   standings  fetch ESPN's group tables so the table position can add stakes
#   sort     how ESPN's group tables rank teams
TOURNAMENT_RULES = {
    "WC":   {"base": 68, "ranking": "FIFA", "scale": 60, "advance": 2,
             "standings": True,  "sort": "points"},
    "GOLD": {"base": 50, "ranking": "FIFA", "scale": 60, "advance": 2,
             "standings": True,  "sort": "points"},
    "CCC":  {"base": 48, "ranking": None,   "scale": 60, "advance": 2,
             "standings": False, "sort": "points"},   # knockout format, no groups
    "WBC":  {"base": 58, "ranking": "WBSC", "scale": 20, "advance": 2,
             "standings": True,  "sort": "winPercent"},
}

STAGE_BONUS = {"unknown": 0, "group": 0, "r32": 6, "r16": 8, "third": 8,
               "quarterfinal": 15, "semifinal": 22, "final": 30}
STAGE_LABEL = {"unknown": "", "group": "group stage", "r32": "round of 32",
               "r16": "round of 16", "third": "third-place match",
               "quarterfinal": "quarterfinal", "semifinal": "semifinal",
               "final": "final"}

# Most points a matchup's team strength can add or remove, and the most the
# group table can add or remove (that one fades in as matchdays pass).
Q_RANGE = 10
S_RANGE = 10

RANKINGS_FILE = Path(__file__).parent / "rankings.csv"

# ESPN and the ranking lists sometimes spell a country differently.
TEAM_ALIASES = {
    "usa": "unitedstates", "unitedstatesofamerica": "unitedstates",
    "republicofkorea": "southkorea", "korearepublic": "southkorea",
    "islamicrepublicofiran": "iran", "iriran": "iran",
    "turkiye": "turkey", "congodr": "drcongo",
    "democraticrepublicofcongo": "drcongo", "cotedivoire": "ivorycoast",
    "czechia": "czechrepublic", "bosniaherzegovina": "bosniaandherzegovina",
    "capeverdeislands": "capeverde", "caboverde": "capeverde",
    "taiwan": "chinesetaipei",
}

# Score = 100 * season-stage * (W_STAKE*avg stake + W_BOTH*min stake + W_QUALITY*avg team quality)
W_STAKE, W_BOTH, W_QUALITY = 0.50, 0.25, 0.25

# Early-season discount. 1.0 = no discount, 0.5 = early games count half.
STAGE_FLOOR = 0.7


def find_groups(node, out):
    """Walk the JSON and collect every standings table found."""
    if isinstance(node, dict):
        standings = node.get("standings")
        if isinstance(standings, dict) and standings.get("entries"):
            name = node.get("name") or node.get("abbreviation") or "League"
            out.append((name, standings["entries"]))
        for value in node.values():
            find_groups(value, out)
    elif isinstance(node, list):
        for item in node:
            find_groups(item, out)


def stat_map(entry):
    return {s.get("name"): s.get("value") for s in entry.get("stats", [])
            if s.get("name")}


def setup_tables(cursor):
    cursor.execute("CREATE TABLE IF NOT EXISTS standing_stats (league TEXT, team TEXT, stats TEXT, PRIMARY KEY (league, team))")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS standings (
            league_name TEXT, group_name TEXT, team_name TEXT,
            team_rank INTEGER, games_played INTEGER, wins REAL,
            points REAL, last_updated TEXT,
            PRIMARY KEY (league_name, team_name)
        )
    """)
    for col, kind in [("importance_score", "INTEGER"),
                      ("importance_reason", "TEXT"),
                      ("event_stage", "TEXT")]:
        try:
            cursor.execute(f"ALTER TABLE upcoming_events ADD COLUMN {col} {kind}")
        except sqlite3.OperationalError:
            pass  # column already exists


def collect_standings(cursor, key):
    label, path, _ = LEAGUES[key]
    rule = RULES[key]
    print(f"\n--- Standings: {label} ---")

    # ESPN's soccer tables come back empty when a season type is sent (the World Cup and
    # Gold Cup tables work without one); the American leagues need it. Try both ways.
    url = f"{STANDINGS_BASE}/{path}/standings"
    attempts = [None, {"seasontype": 2}] if path.startswith("soccer/") else [{"seasontype": 2}, None]
    groups, reached = [], False
    for params in attempts:
        response = requests.get(url, params=params, timeout=20)
        if not response.ok:
            print("HTTP", response.status_code, response.text[:150])
            continue
        reached = True
        groups = []
        find_groups(response.json(), groups)
        if groups:
            break
    print("Tables found:", [(n, len(e)) for n, e in groups])
    if not reached:
        return 0
    if not groups:
        print("  No tables published right now - keeping any older standings.")
        return 0

    cursor.execute("DELETE FROM standings WHERE league_name = ?", (label,))
    saved = 0

    for group_name, entries in groups:
        rows = []
        for entry in entries:
            team = entry.get("team") or {}
            name = team.get("displayName")
            if not name:
                continue
            stats = stat_map(entry)
            cursor.execute("INSERT OR REPLACE INTO standing_stats VALUES (?,?,?)", (label, name, json.dumps(stats)))
            wins = stats.get("wins") or 0
            gp = stats.get("gamesPlayed") or (
                wins + (stats.get("losses") or 0) + (stats.get("ties") or 0)
                + (stats.get("otLosses") or 0)
            )
            points = stats.get("points") or 0
            if rule["sort"] == "winPercent":
                sort_value = stats.get("winPercent")
                if sort_value is None:
                    sort_value = wins / gp if gp else 0
            else:
                sort_value = points
            rows.append((sort_value, wins, name, gp, points))

        rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
        if path in ("soccer/eng.1", "soccer/uefa.champions"):
            goals = {(e.get("team") or {}).get("displayName"): stat_map(e) for e in entries}
            rows.sort(key=lambda r: (r[0], goals[r[2]].get("pointDifferential") or 0,
                                     goals[r[2]].get("pointsFor") or 0), reverse=True)

        for rank, (_, wins, name, gp, points) in enumerate(rows, start=1):
            cursor.execute(
                "INSERT OR REPLACE INTO standings VALUES (?,?,?,?,?,?,?,?)",
                (label, group_name, name, rank, int(gp), wins, points,
                 datetime.now(timezone.utc).isoformat()),
            )
            saved += 1

    print("Teams saved:", saved)
    return saved


def stake(rank, zones):
    """1.0 if the rank is inside a zone that matters, fading to 0 for teams
    chasing it. The fade width scales with the zone (about a third of its size,
    at least 2 spots), so it adapts to each league."""
    best = 0.0
    for zone in zones:
        first, last = zone[0], zone[1]
        if first <= rank <= last:
            return 1.0
        distance = first - rank if rank < first else rank - last
        fade = max(2, round((last - first + 1) / 3))
        best = max(best, 1 - distance / (fade + 1))
    return max(best, 0.0)


def stake_note(stakes, noun):
    """Plain-English summary of where the two teams stand."""
    states = tuple(sorted(
        "in" if s >= 1 else "chasing" if s > 0 else "out" for s in stakes))
    notes = {
        ("in", "in"):           f"both teams in {noun} position",
        ("chasing", "in"):      f"one team in {noun} position, one chasing",
        ("in", "out"):          f"one team in {noun} position",
        ("chasing", "chasing"): f"both teams chasing {noun} position",
        ("chasing", "out"):     f"one team chasing {noun} position",
    }
    return notes.get(states, "")


def game_score(home, away, rule):
    """home/away are (rank, games_played, group_size). Returns (score, stakes)."""
    stakes, qualities, played = [], [], []
    for rank, gp, size, *_ in (home, away):
        stakes.append(stake(rank, rule["zones"]))
        qualities.append(1 - (rank - 1) / max(size - 1, 1))
        played.append(gp)

    avg_stake = sum(stakes) / 2
    both = min(stakes)
    quality = sum(qualities) / 2
    progress = min(sum(played) / 2 / rule["games"], 1)
    stage = STAGE_FLOOR + (1 - STAGE_FLOOR) * progress

    raw = W_STAKE * avg_stake + W_BOTH * both + W_QUALITY * quality
    return round(100 * stage * raw), stakes


W_RIVAL = 0.10      # extra for direct rivals: both teams close to the same line
OPENER_SCORE = 62   # new season, but ESPN has not published a fresh table yet (we still hold last season's)


def game_analysis(home, away, rule, tables):
    """Race-aware score for leagues with a points or win-loss table.
    home/away = (rank, games_played, group_size, group, wins, points). Returns (score, note)."""
    zones = league_rules.zones_of(rule)
    infos, qualities, played = [], [], []
    for rank, gp, size, group, wins, points in (home, away):
        infos.append(race.team_stake(rank, gp or 0, wins or 0, points or 0, zones, tables[group], rule))
        qualities.append(1 - (rank - 1) / max(size - 1, 1))
        played.append(gp or 0)

    stakes = [i["stake"] for i in infos]
    rival = race.rivals(infos[0], infos[1], rule)
    progress = min(sum(played) / 2 / rule["games"], 1)
    stage = STAGE_FLOOR + (1 - STAGE_FLOOR) * progress
    raw = (W_STAKE * sum(stakes) / 2 + W_BOTH * min(stakes)
           + W_QUALITY * sum(qualities) / 2 + (W_RIVAL if rival else 0))
    return min(100, round(100 * stage * raw)), race.note(infos[0], infos[1], rule, rival)


def score_games(cursor, key):
    rule = league_rules.rules_for(key) if key in RULES else EXTERNAL_RULES[key]
    label = rule.get("label") or LEAGUES[key][0]
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")

    cursor.execute(
        "SELECT team_name, team_rank, games_played, "
        "(SELECT COUNT(*) FROM standings s2 "
        " WHERE s2.league_name = s.league_name AND s2.group_name = s.group_name), "
        "group_name, wins, points "
        "FROM standings s WHERE league_name = ?", (label,))
    table_rows = cursor.fetchall()
    teams = {r[0]: r[1:] for r in table_rows}          # (rank, gp, size, group, wins, points)
    tables = {}
    if rule.get("metric"):
        by_group = {}
        for _, rank, gp, _, group, wins, points in table_rows:
            by_group.setdefault(group, []).append((rank, wins or 0, gp or 0, points or 0))
        tables = {g: race.Table(rows, rule["metric"]) for g, rows in by_group.items()}

    cursor.execute(
        "SELECT event_id, home_team, away_team, event_stage FROM upcoming_events "
        "WHERE league_name = ? AND event_date >= ?", (label, today))
    games = cursor.fetchall()

    scored, playoff_games, unmatched = 0, 0, set()
    for event_id, home, away, stage_raw in games:
        post = postseason.detect(key, stage_raw)        # None = regular season
        known = home in teams and away in teams
        if not known and not post:
            unmatched.update(t for t in (home, away) if t not in teams)
            continue

        away_tag = f"#{teams[away][0]} {away}" if away in teams else away
        home_tag = f"#{teams[home][0]} {home}" if home in teams else home
        reason = f"{away_tag} at {home_tag}"
        stage = classify_stage(stage_raw) if rule.get("knockout_base") else "unknown"

        if post and post["kind"] == "fixed":
            # Playoff game: the round decides the importance, not the standings
            score = min(100, post["value"] + post["bump"])
            reason += f" - {post['label']}"
            if post["context"]:
                reason += f" \u00B7 {post['context']}"
            playoff_games += 1
        elif stage in KNOCKOUT_STAGES and known:
            # Knockout round: fixed importance by round, no table needed
            score = min(100, rule["knockout_base"] + STAGE_BONUS[stage])
            reason += f" - {label} {STAGE_LABEL[stage]}"
        elif known and rule.get("games") and min(teams[home][1] or 0, teams[away][1] or 0) >= rule["games"]:
            # Both teams have already played a full season, so the saved table is LAST season's final one:
            # this is a new season whose table ESPN has not started yet. Show it as an opener, don't score it
            # against stale standings.
            score = min(OPENER_SCORE, postseason.REGULAR_CAP.get(key, 100))
            reason += " - season opener"
        elif known:
            if tables:
                score, note = game_analysis(teams[home], teams[away], rule, tables)
            else:
                score, stakes = game_score(teams[home], teams[away], rule)
                note = stake_note(stakes, rule["noun"])
            score = postseason.cap(key, score)
            if note:
                reason += f" - {note}"
        else:
            continue

        cursor.execute(
            "UPDATE upcoming_events SET importance_score = ?, "
            "importance_reason = ? WHERE event_id = ?",
            (score, reason, event_id))
        scored += 1

    extra = f" ({playoff_games} playoff)" if playoff_games else ""
    print(f"{label}: scored {scored} of {len(games)} games{extra}")
    if unmatched:
        print("  No standings match for:", sorted(unmatched))


def score_esports_games(cursor):
    """Esports matches saved by esports_collector.py: tier + event + round + best-of."""
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
    marks = ",".join("?" * len(esports.LABELS))
    cursor.execute(
        "SELECT event_id, league_name, home_team, away_team, event_stage FROM upcoming_events "
        f"WHERE league_name IN ({marks}) AND event_date >= ?", (*esports.LABELS, today))
    games = cursor.fetchall()

    counts, no_tier = {}, 0
    for event_id, league, home, away, stage_raw in games:
        score, reason = esports.score_match(home, away, stage_raw)
        if not esports.parse_fields(stage_raw).get("tier"):
            no_tier += 1
        cursor.execute(
            "UPDATE upcoming_events SET importance_score = ?, "
            "importance_reason = ? WHERE event_id = ?", (score, reason, event_id))
        counts[league] = counts.get(league, 0) + 1

    print("Esports: scored", counts or "0 matches")
    if no_tier:
        print(f"  {no_tier} matches had no tier info (scored with a default base)")


def collect_poll(key):
    """Return {team display name: rank} from the CFP or AP poll."""
    label, path, _ = LEAGUES[key]
    print(f"\n--- Poll: {label} ---")

    response = requests.get(f"{BASE}/{path}/rankings", timeout=20)
    if not response.ok:
        print("HTTP", response.status_code, response.text[:150])
        return {}

    polls = response.json().get("rankings") or []
    print("Polls found:", [p.get("name") for p in polls])
    if not polls:
        return {}

    def priority(poll):
        name = (poll.get("name") or "").lower()
        if "playoff" in name:
            return 0
        if name.startswith("ap"):
            return 1
        return 2

    poll = sorted(polls, key=priority)[0]
    print("Using:", poll.get("name"))

    ranks = {}
    for item in poll.get("ranks") or []:
        team = item.get("team") or {}
        name = team.get("displayName") or " ".join(
            filter(None, [team.get("location"), team.get("name")]))
        rank = item.get("current")
        if name and rank:
            ranks[name] = rank
    print("Ranked teams:", len(ranks))
    return ranks


def score_poll_games(cursor, key, ranks):
    label = LEAGUES[key][0]
    rule = POLL_RULES[key]
    w_quality, w_both, w_stake = rule["weights"]
    now = datetime.now(TIMEZONE)
    today = now.strftime("%Y-%m-%d")

    if rule["start"]:
        year = now.year if now.month >= 11 else now.year - 1
        start = datetime(year, *rule["start"], tzinfo=TIMEZONE)
        progress = min(max((now - start).days / rule["days"], 0), 1)
        stage = 0.5 + 0.5 * progress
    else:
        stage = 1.0  # late-season football: conference title games, bowls, CFP

    cursor.execute(
        "SELECT event_id, home_team, away_team, event_stage FROM upcoming_events "
        "WHERE league_name = ? AND event_date >= ?", (label, today))
    games = cursor.fetchall()

    def quality(rank):
        return (26 - rank) / 25 if rank and rank <= 25 else 0

    def stake_of(rank):
        return stake(rank, rule["zones"]) if rank else 0

    def tag(name, rank):
        return f"#{rank} {name}" if rank else name

    scored = involving_ranked = playoff_games = 0
    for event_id, home, away, stage_raw in games:
        hr, ar = ranks.get(home), ranks.get(away)
        if hr or ar:
            involving_ranked += 1

        q = (quality(hr) + quality(ar)) / 2
        both = 1 if (hr and ar) else 0
        post = postseason.detect(key, stage_raw)        # None = regular season

        if post:
            # Postseason: the round decides it (CFP / NCAA Tournament rounds), or a
            # base that rises with team quality (bowls, conference championship games)
            if post["kind"] == "fixed":
                score = min(100, post["value"] + post["bump"])
            else:
                score = min(100, round(post["value"] + 40 * (0.6 * q + 0.4 * both)))
            reason = f"{tag(away, ar)} at {tag(home, hr)} - {post['label']}"
            if post["kind"] == "scaled" and both:
                reason += " \u00B7 ranked matchup"
            playoff_games += 1
        else:
            stakes = [stake_of(hr), stake_of(ar)]
            avg_stake = sum(stakes) / 2
            score = round(100 * stage * (
                w_quality * q + w_both * both + w_stake * avg_stake))
            score = postseason.cap(key, score)

            reason = f"{tag(away, ar)} at {tag(home, hr)}"
            if both:
                reason += " - ranked matchup"
            note = stake_note(stakes, rule["noun"])
            if note:
                reason += f" - {note}"

        cursor.execute(
            "UPDATE upcoming_events SET importance_score = ?, "
            "importance_reason = ? WHERE event_id = ?",
            (score, reason, event_id))
        scored += 1

    extra = f", {playoff_games} postseason" if playoff_games else ""
    print(f"{label}: scored {scored} games, {involving_ranked} involve a ranked team{extra}")
    if ranks and games and involving_ranked == 0:
        print("  No poll names matched any game. Poll names look like:",
              list(ranks)[:5])


def classify_stage(text):
    """Turn ESPN's round wording into one of the STAGE_BONUS keys."""
    t = re.sub(r"[-_/]", " ", (text or "").lower())
    if re.search(r"third place|3rd place|bronze|consolation", t):
        return "third"
    if "semi" in t:
        return "semifinal"
    if "quarter" in t:
        return "quarterfinal"
    if re.search(r"round of 16|last 16", t):
        return "r16"
    if re.search(r"round of 32|last 32", t):
        return "r32"
    if re.search(r"\bfinals?\b", t):
        return "final"
    if re.search(r"group|pool|round one|first round|league phase|matchday", t):
        return "group"
    return "unknown"


def norm_team(name):
    """Lowercase, strip accents and punctuation, apply known spelling aliases."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9]", "", text.lower())
    return TEAM_ALIASES.get(text, text)


def load_rankings():
    """{ranking name: {normalized team: rank}} read from rankings.csv."""
    ranks = {}
    if not RANKINGS_FILE.exists():
        return ranks
    with open(RANKINGS_FILE, encoding="utf-8") as f:
        lines = [ln for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    for row in csv.DictReader(lines):
        try:
            rank = int(row["rank"])
        except (KeyError, TypeError, ValueError):
            continue
        name = (row.get("ranking") or "").strip().upper()
        ranks.setdefault(name, {})[norm_team(row.get("team"))] = rank
    return ranks


def strength(rank, scale):
    """1.0 for the top-ranked team, fading to 0 at `scale` places down."""
    if rank is None:
        return 0.0
    return max(0.0, 1 - (rank - 1) / scale)


def collect_tournament_standings(cursor, key):
    """Save each group table (rank, games played) into the standings table."""
    label, path, _ = LEAGUES[key]
    rule = TOURNAMENT_RULES[key]
    print(f"\n--- Group tables: {label} ---")

    response = requests.get(f"{STANDINGS_BASE}/{path}/standings", timeout=20)
    if not response.ok:
        print("HTTP", response.status_code, "- no group tables available")
        return 0

    groups = []
    find_groups(response.json(), groups)
    print("Tables found:", [(n, len(e)) for n, e in groups])

    cursor.execute("DELETE FROM standings WHERE league_name = ?", (label,))
    saved = 0
    for group_name, entries in groups:
        rows = []
        for entry in entries:
            name = (entry.get("team") or {}).get("displayName")
            if not name:
                continue
            stats = stat_map(entry)
            cursor.execute("INSERT OR REPLACE INTO standing_stats VALUES (?,?,?)", (label, name, json.dumps(stats)))
            wins = stats.get("wins") or 0
            gp = stats.get("gamesPlayed") or 0
            points = stats.get("points") or 0
            if rule["sort"] == "winPercent":
                primary = stats.get("winPercent")
                if primary is None:
                    primary = wins / gp if gp else 0
            else:
                primary = points
            diff = stats.get("pointDifferential") or 0
            rows.append({"name": name, "gp": gp, "wins": wins, "points": points,
                         "espn_rank": stats.get("rank"),
                         "sort": (primary, diff, wins)})

        # Prefer ESPN's own ranking (it applies the official tiebreakers)
        # when it is a clean 1..N within this group; otherwise compute one.
        espn = sorted(int(r["espn_rank"]) for r in rows if r["espn_rank"])
        if rows and espn == list(range(1, len(rows) + 1)):
            ordered = sorted(rows, key=lambda r: int(r["espn_rank"]))
        else:
            ordered = sorted(rows, key=lambda r: r["sort"], reverse=True)

        for rank, r in enumerate(ordered, start=1):
            cursor.execute(
                "INSERT OR REPLACE INTO standings VALUES (?,?,?,?,?,?,?,?)",
                (label, group_name, r["name"], rank, int(r["gp"]), r["wins"],
                 r["points"], datetime.now(timezone.utc).isoformat()))
            saved += 1

    print("Teams saved:", saved)
    return saved


def tournament_score(rule, stage, ranks, standing):
    """ranks: the two teams' world-ranking positions (None if unknown).
    standing: None, or ((rank, games_played, group_size) x2) for a group game.
    Returns (score, stakes, weight)."""
    score = rule["base"] + STAGE_BONUS[stage]

    # Layer 1: how strong are the two teams?
    if any(r is not None for r in ranks):
        strengths = [strength(r, rule["scale"]) for r in ranks]
        score += Q_RANGE * (sum(strengths) - 1)      # -Q (two minnows) .. +Q (two giants)

    # Layer 2: what does the group table say is at stake?
    stakes, weight = [], 0.0
    if standing:
        zones = [(1, rule["advance"])]
        stakes = [stake(rank, zones) for rank, gp, size in standing]
        gp_avg = sum(gp for _, gp, _ in standing) / 2
        weight = min(1.0, gp_avg / max(standing[0][2] - 2, 1))   # 0 on matchday 1, 1 on the last
        score += S_RANGE * weight * (sum(stakes) - 1)

    return max(0, min(100, round(score))), stakes, weight


def score_tournament_games(cursor, key):
    label = LEAGUES[key][0]
    rule = TOURNAMENT_RULES[key]
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
    rankings = load_rankings().get((rule["ranking"] or "").upper(), {})

    cursor.execute(
        "SELECT team_name, team_rank, games_played, "
        "(SELECT COUNT(*) FROM standings s2 "
        " WHERE s2.league_name = s.league_name AND s2.group_name = s.group_name), "
        "group_name FROM standings s WHERE league_name = ?", (label,))
    teams = {r[0]: (r[1], r[2], r[3], r[4]) for r in cursor.fetchall()}

    cursor.execute(
        "SELECT event_id, home_team, away_team, event_stage FROM upcoming_events "
        "WHERE league_name = ? AND event_date >= ?", (label, today))
    games = cursor.fetchall()

    def tag(name, rank):
        return f"#{rank} {name}" if rank else name

    counts, group_games, unmatched = {}, 0, set()
    for event_id, home, away, stage_raw in games:
        stage = classify_stage(stage_raw)
        counts[stage] = counts.get(stage, 0) + 1
        ranks = (rankings.get(norm_team(home)), rankings.get(norm_team(away)))
        if rankings:
            unmatched.update(n for n, r in zip((home, away), ranks) if r is None)

        # A group game = round says group (or is unknown) AND both teams share a table
        standing = None
        h, a = teams.get(home), teams.get(away)
        group_over = bool(h and a) and h[1] >= h[2] - 1 and a[1] >= a[2] - 1     # every group game already played
        if stage in ("group", "unknown") and h and a and h[3] == a[3] and not group_over:
            standing = (h[:3], a[:3])
            group_games += 1

        score, stakes, weight = tournament_score(rule, stage, ranks, standing)

        stage_desc = STAGE_LABEL[stage]
        if standing:
            matchday = max(h[1], a[1]) + 1
            stage_desc = f"group stage, matchday {matchday} of {h[2] - 1}"
        reason = f"{tag(away, ranks[1])} at {tag(home, ranks[0])} - {label} {stage_desc}".strip()
        if standing and weight > 0:
            note = stake_note(stakes, "qualifying")
            if note:
                reason += f" - {note}"

        cursor.execute(
            "UPDATE upcoming_events SET importance_score = ?, "
            "importance_reason = ? WHERE event_id = ?",
            (score, reason, event_id))

    print(f"{label}: scored {len(games)} games", counts if games else "")
    if games and rule["ranking"] and not rankings:
        print(f"  No {rule['ranking']} rows in rankings.csv - team strength skipped.")
    elif unmatched:
        print("  Not in rankings.csv (counted as unranked):", sorted(unmatched)[:12])
    if games and not group_games and rule["standings"]:
        print("  No group tables matched these games - group stakes skipped.")
    if games and set(counts) == {"unknown"} and not group_games:
        print("  Round names not recognized - run check_stage.py to see what ESPN sends.")


def print_league_summary(cursor):
    """Every league with scored upcoming games, so quieter leagues (esports, soccer...)
    are visible even when the top-15 list above is all playoff football."""
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
    print("\n" + "=" * 45)
    print("UPCOMING GAMES SCORED, BY LEAGUE")
    print("=" * 45)
    rows = cursor.execute(
        "SELECT league_name, COUNT(*), MAX(importance_score) FROM upcoming_events "
        "WHERE event_date >= ? AND importance_score IS NOT NULL "
        "GROUP BY league_name ORDER BY MAX(importance_score) DESC", (today,)).fetchall()
    for league, count, best in rows:
        print(f"  {league:<24} {count:>4} games   best score {best}")
    missing = [label for label in esports.LABELS if label not in {r[0] for r in rows}]
    if missing:
        print(f"  (no scored games yet for: {', '.join(missing)})")
    try:
        golf = cursor.execute(
            "SELECT COUNT(*) FROM golf_events WHERE importance_score >= 55 "
            "AND (end_date = '' OR end_date >= ?)", (today,)).fetchone()[0]
        print(f"  {'Golf (rated events ahead)':<24} {golf:>4} events")
    except sqlite3.OperationalError:
        pass


def main():
    connection = sqlite3.connect(DATABASE, timeout=60)
    cursor = connection.cursor()
    setup_tables(cursor)
    connection.commit()

    for key in ENABLED:
        try:
            if key in POLL_RULES:
                ranks = collect_poll(key)
                score_poll_games(cursor, key, ranks)
            elif key in RULES:
                collect_standings(cursor, key)
                score_games(cursor, key)
            elif key in TOURNAMENT_RULES:
                if TOURNAMENT_RULES[key]["standings"]:
                    collect_tournament_standings(cursor, key)
                score_tournament_games(cursor, key)
            else:
                print(f"\nNo rules defined for {key}, skipping.")
            connection.commit()     # save this league and release the lock
        except (requests.exceptions.RequestException, sqlite3.Error, ValueError) as error:
            connection.rollback()
            print(f"{key} failed:", error)

    # Leagues collected elsewhere (volleyball): only scored once they have games saved
    for key, rule in EXTERNAL_RULES.items():
        has_games = cursor.execute(
            "SELECT 1 FROM upcoming_events WHERE league_name = ? LIMIT 1",
            (rule["label"],)).fetchone()
        if has_games:
            try:
                score_games(cursor, key)
            except sqlite3.Error as error:
                print(f"{key} failed:", error)

    # Esports (collected from PandaScore): only scored once matches are saved
    marks = ",".join("?" * len(esports.LABELS))
    if cursor.execute(f"SELECT 1 FROM upcoming_events WHERE league_name IN ({marks}) LIMIT 1",
                      esports.LABELS).fetchone():
        try:
            score_esports_games(cursor)
        except sqlite3.Error as error:
            print("Esports scoring failed:", error)
    else:
        print("\nEsports: no matches saved yet. importance.py only SCORES them - "
              "run  python esports_collector.py  first (it needs PANDASCORE_TOKEN in .env).")
    connection.commit()

    print("\n" + "=" * 45)
    print("TOP GAMES BY IMPORTANCE")
    print("=" * 45)
    cursor.execute(
        "SELECT importance_score, league_name, event_date, importance_reason "
        "FROM upcoming_events WHERE importance_score IS NOT NULL "
        "ORDER BY importance_score DESC LIMIT 15")
    for score, league, date, reason in cursor.fetchall():
        print(f"{score:>3}  {league:<8} {date}  {reason}")

    print_league_summary(cursor)
    connection.close()


if __name__ == "__main__":
    main()
