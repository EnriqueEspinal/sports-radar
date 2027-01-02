"""Collect esports matches (Valorant, Call of Duty, Rocket League) from PandaScore.

Setup: add  PANDASCORE_TOKEN=your_token  to .env and run  python test_esports.py  first.

python esports_collector.py
"""
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

DATABASE = HERE / "sports_radar.db"
TIMEZONE = ZoneInfo("America/Chicago")
BASE = "https://api.pandascore.co"

# key: label (must match esports.LABELS) and the URL names PandaScore may use for the game
GAMES = {
    "VAL": {"label": "Valorant",      "paths": ["valorant"]},
    "COD": {"label": "Call of Duty",  "paths": ["codmw", "cod"]},
    "RL":  {"label": "Rocket League", "paths": ["rl", "rocket-league"]},
}

KEEP_TIERS = {"s", "a", "b", "c", "d"}           # add "b" for more events; matches with no tier info are kept
DAYS_AHEAD = 14
MAX_PAGES = 6                     # 100 matches per page; the free plan allows 1,000 requests/hour

_remaining = "?"


def api(path, **params):
    """Return (status code, parsed JSON or None)."""
    global _remaining
    token = os.getenv("PANDASCORE_TOKEN")
    if not token:
        print("ERROR: add PANDASCORE_TOKEN=your_token to your .env file")
        sys.exit(1)
    try:
        response = requests.get(f"{BASE}/{path}", params=params, timeout=30,
                                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    except requests.exceptions.RequestException as error:
        print(f"  /{path}: connection failed ({error})")
        return 0, None
    _remaining = response.headers.get("X-Rate-Limit-Remaining", _remaining)
    if not response.ok:
        return response.status_code, None
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def fetch_matches(path, kind):
    """kind is 'running' or 'upcoming'. Returns (matches, status of the last call)."""
    matches = []
    for page in range(1, MAX_PAGES + 1):
        status, data = api(f"{path}/matches/{kind}", per_page=100, page=page, sort="scheduled_at")
        if not isinstance(data, list):
            return matches, status
        matches += data
        if len(data) < 100:
            break
    return matches, 200


def ensure_columns(cursor):
    cursor.execute("CREATE TABLE IF NOT EXISTS team_logos (league TEXT, team TEXT, logo TEXT, abbr TEXT, PRIMARY KEY (league, team))")
    try:
        cursor.execute("ALTER TABLE upcoming_events ADD COLUMN event_stage TEXT")
    except sqlite3.OperationalError:
        pass


def clean(value):
    return str(value).replace("|", "/").strip()


def stage_text(match, tier):
    tournament, serie, league = (match.get(k) or {} for k in ("tournament", "serie", "league"))
    fields = {
        "tier": tier,
        "bo": match.get("number_of_games"),
        "league": league.get("name"),
        "serie": serie.get("full_name") or serie.get("name"),
        "tournament": tournament.get("name"),
        "match": match.get("name"),
    }
    return " | ".join(f"{k}={clean(v)}" for k, v in fields.items() if v not in (None, ""))


def save_match(cursor, label, match, window_end, skipped=None):
    tournament = match.get("tournament") or {}
    serie = match.get("serie") or {}
    tier = str(tournament.get("tier") or serie.get("tier") or "").lower()
    if tier and tier not in KEEP_TIERS:
        if skipped is not None:
            skipped[((match.get("league") or {}).get("name"), tier)] += 1
        return 0
    event_id = f"PANDASCORE:{match.get('id')}"
    if match.get("status") == "canceled":
        cursor.execute("DELETE FROM upcoming_events WHERE event_id = ?", (event_id,))
        return 0

    stamp = match.get("scheduled_at") or match.get("begin_at")
    if not match.get("id") or not stamp:
        return 0
    when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    local = when.astimezone(TIMEZONE)
    if when > window_end and match.get("status") != "running":
        return 0

    teams = [(o.get("opponent") or {}).get("name") or "TBD" for o in match.get("opponents") or []]
    teams += ["TBD"] * (2 - len(teams))
    if teams[0] == "TBD" and teams[1] == "TBD":       # nobody qualified yet: nothing to show
        cursor.execute("DELETE FROM upcoming_events WHERE event_id = ?", (event_id,))
        return 0
    for o in match.get("opponents") or []:
        info = o.get("opponent") or {}
        if info.get("image_url"):
            cursor.execute("INSERT OR REPLACE INTO team_logos VALUES (?,?,?,?)",
                           (label, info.get("name"), info["image_url"], info.get("acronym")))
    league = match.get("league") or {}
    if league.get("image_url"):          # the league's own logo (blank team name)
        cursor.execute("INSERT OR REPLACE INTO team_logos VALUES (?,?,?,?)", (label, "", league["image_url"], ""))
    cursor.execute(
        """
        INSERT OR REPLACE INTO upcoming_events (
            event_id, event_name, league_id, league_name, season,
            home_team, away_team, event_date, event_time,
            event_timestamp, event_status, provider, last_updated, event_stage
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (event_id, f"{teams[0]} vs {teams[1]}", f"PANDASCORE:{league.get('id')}", label,
         str(serie.get("year") or ""), teams[0], teams[1],
         local.strftime("%Y-%m-%d"), local.strftime("%H:%M:%S"), str(int(when.timestamp())),
         match.get("status"), "PandaScore", datetime.now(timezone.utc).isoformat(),
         stage_text(match, tier)))
    return 1


def collect_game(cursor, key, cfg, window_end):
    print(f"\n--- {cfg['label']} ---")
    for path in cfg["paths"]:
        running, status = fetch_matches(path, "running")
        if status in (401, 403):
            print(f"  PandaScore refused the request (HTTP {status}) - check your token and plan.")
            return 0
        if status == 404 or (not running and status != 200):
            continue                                   # try the next name for this game
        upcoming, _ = fetch_matches(path, "upcoming")
        unique = {m.get("id"): m for m in running + upcoming}
        skipped = Counter()
        saved = sum(save_match(cursor, cfg["label"], m, window_end, skipped) for m in unique.values())
        print(f"  '{path}': {len(unique)} matches found, {saved} saved (tiers {sorted(KEEP_TIERS)})")
        if skipped:
            top = ", ".join(f"{league} (tier {tier}) x{n}" for (league, tier), n in skipped.most_common(6))
            print(f"  skipped for tier: {top}")
        return saved
    print("  No working path found - run test_esports.py to see what PandaScore accepts.")
    return 0


def main():
    window_end = datetime.now(timezone.utc) + timedelta(days=DAYS_AHEAD)
    connection = sqlite3.connect(DATABASE, timeout=60)
    cursor = connection.cursor()
    ensure_columns(cursor)
    connection.commit()
    total = 0
    for key, cfg in GAMES.items():
        total += collect_game(cursor, key, cfg, window_end)
        connection.commit()     # release the lock before the next download
    connection.commit()
    connection.close()
    print(f"\nEsports matches saved: {total} | requests left this hour: {_remaining}")


if __name__ == "__main__":
    main()
