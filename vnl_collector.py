"""Collect Volleyball Nations League games and standings from API-Sports.

Setup: run  python test_vnl.py  and put the two league ids in VNL_LEAGUES below.

python vnl_collector.py                    run (does nothing outside the VNL window)
python vnl_collector.py --force            ignore the date window, e.g. to test
python vnl_collector.py --force --season 2026
"""
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

DATABASE = HERE / "sports_radar.db"
TIMEZONE = ZoneInfo("America/Chicago")
BASE = "https://v1.volleyball.api-sports.io"

# The label must match the one in importance.py (EXTERNAL_RULES).
VNL_LEAGUES = {
    "VNL_M": {"label": "VNL Men",   "league_id": None},    # <- fill in from test_vnl.py
    "VNL_W": {"label": "VNL Women", "league_id": None},    # <- fill in from test_vnl.py
}

# Only call the API during this window each year (month, day), to save your daily quota.
# The preliminary round usually starts in late May / early June and the finals end in July.
ACTIVE_FROM = (5, 15)
ACTIVE_UNTIL = (8, 5)


def in_window(today):
    return ACTIVE_FROM <= (today.month, today.day) <= ACTIVE_UNTIL


def api(path, **params):
    key = os.getenv("API_SPORTS_KEY")
    if not key:
        print("ERROR: API key not found in .env")
        return None
    try:
        response = requests.get(f"{BASE}/{path}", headers={"x-apisports-key": key},
                                params=params, timeout=30)
        response.raise_for_status()
        data = response.json()
    except (requests.exceptions.RequestException, ValueError) as error:
        print(f"  /{path} failed:", error)
        return None
    if data.get("errors"):
        print(f"  /{path}:", data["errors"])
        return None
    print(f"  /{path}: ok, requests left today: {response.headers.get('x-ratelimit-requests-remaining', '?')}")
    return data.get("response") or []


def ensure_tables(cursor):
    """Make sure everything we write to exists, even on a fresh database."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS standings (
            league_name TEXT, group_name TEXT, team_name TEXT,
            team_rank INTEGER, games_played INTEGER, wins REAL,
            points REAL, last_updated TEXT,
            PRIMARY KEY (league_name, team_name)
        )
    """)
    try:
        cursor.execute("ALTER TABLE upcoming_events ADD COLUMN event_stage TEXT")
    except sqlite3.OperationalError:
        pass    # column already there


def when_of(game):
    stamp = game.get("timestamp")
    if stamp:
        return datetime.fromtimestamp(int(stamp), tz=timezone.utc).astimezone(TIMEZONE)
    parsed = datetime.fromisoformat(str(game["date"]).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(TIMEZONE)


def save_games(cursor, key, cfg, season, games):
    saved = 0
    for game in games:
        try:
            local = when_of(game)
        except (KeyError, ValueError, TypeError):
            continue
        teams = game.get("teams") or {}
        home = (teams.get("home") or {}).get("name")
        away = (teams.get("away") or {}).get("name")
        if not game.get("id") or not home or not away:
            continue
        stage = " ".join(str(x) for x in (game.get("stage"), game.get("week")) if x)
        cursor.execute(
            """
            INSERT OR REPLACE INTO upcoming_events (
                event_id, event_name, league_id, league_name, season,
                home_team, away_team, event_date, event_time,
                event_timestamp, event_status, provider, last_updated, event_stage
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (f"API-VOLLEYBALL:{game['id']}", f"{home} vs {away}",
             f"API-VOLLEYBALL:{cfg['league_id']}", cfg["label"], str(season),
             home, away, local.strftime("%Y-%m-%d"), local.strftime("%H:%M:%S"),
             str(int(local.timestamp())), (game.get("status") or {}).get("long"),
             "API-Volleyball", datetime.now(timezone.utc).isoformat(), stage))
        saved += 1
    return saved


def save_standings(cursor, label, response):
    """Keep the biggest table (the 18-team preliminary round)."""
    if not response:
        return 0
    tables = response if isinstance(response[0], list) else [response]
    table = max(tables, key=len)
    cursor.execute("DELETE FROM standings WHERE league_name = ?", (label,))
    saved = 0
    for index, row in enumerate(table, start=1):
        name = (row.get("team") or {}).get("name")
        if not name:
            continue
        stats = row.get("games") or {}
        won = stats.get("win")
        wins = (won.get("total") if isinstance(won, dict) else won) or 0
        points = row.get("points")
        points = points if isinstance(points, (int, float)) else 0
        cursor.execute(
            "INSERT OR REPLACE INTO standings VALUES (?,?,?,?,?,?,?,?)",
            (label, "Preliminary Round", name, int(row.get("position") or index),
             int(stats.get("played") or 0), wins, points,
             datetime.now(timezone.utc).isoformat()))
        saved += 1
    return saved


def main():
    force = "--force" in sys.argv
    today = datetime.now(TIMEZONE).date()
    if not force and not in_window(today):
        print("VNL: outside the Nations League window, nothing to do.")
        return

    season = today.year
    if "--season" in sys.argv:
        season = int(sys.argv[sys.argv.index("--season") + 1])

    connection = sqlite3.connect(DATABASE)
    cursor = connection.cursor()
    ensure_tables(cursor)
    if not all(cfg["league_id"] for cfg in VNL_LEAGUES.values()):
        for lg in api("leagues", search="Nations League") or []:
            name = (lg.get("name") or "").lower()
            if name.startswith("nations league"):
                key = "VNL_W" if "women" in name else "VNL_M"
                VNL_LEAGUES[key]["league_id"] = VNL_LEAGUES[key]["league_id"] or lg.get("id")
                print(f"  {key}: using league {lg.get('id')} ({lg.get('name')})")
    for key, cfg in VNL_LEAGUES.items():
        if not cfg["league_id"]:
            print(f"{key}: no league_id set yet - run test_vnl.py and fill it in at the top of vnl_collector.py")
            continue
        print(f"\n--- {cfg['label']} {season} ---")
        games = api("games", league=cfg["league_id"], season=season)
        if games is not None:
            print("  games saved:", save_games(cursor, key, cfg, season, games))
        table = api("standings", league=cfg["league_id"], season=season)
        if table is not None:
            print("  teams in standings:", save_standings(cursor, cfg["label"], table))
    connection.commit()
    connection.close()


if __name__ == "__main__":
    main()
