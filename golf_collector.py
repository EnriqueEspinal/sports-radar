"""Collect golf tournaments and leaderboards from ESPN into sports_radar.db.

Run on its own:  python golf_collector.py
It saves the whole season calendar (with an importance rating for every event)
plus the full leaderboard of whatever tournament is on right now.
"""
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).parent
DATABASE = HERE / "sports_radar.db"
BASE = "https://site.api.espn.com/apis/site/v2/sports/golf"
WEB_BASE = "https://site.web.api.espn.com/apis/site/v2/sports/golf"   # backup host
TOURS = ["pga", "lpga"]          # add or remove tours here

# ESPN sometimes rejects requests (HTTP 403) depending on the "user agent" a program
# sends. We try Python's default first, then this one. Edit it to identify your own
# project (a link to a repo or a contact email both work well).
USER_AGENT = "UniversalSportsRadar/1.0 (+https://github.com/your-username/UniversalSportsRadar)"
_AGENTS = [None, USER_AGENT]     # None = requests' default; the one that works moves to the front

# How important is each event? First matching pattern wins. Patterns run on the
# event name after clean_name() (lowercase, no periods). Anything unmatched with
# a purse of $20M+ is treated as a signature-level event, which should catch new
# elevated events nobody has added here yet.
EVENT_TIERS = {
    "pga": [
        (r"\bmasters\b",                  95, "Major"),
        (r"\bpga championship\b",         95, "Major"),
        (r"\bus open\b",                  95, "Major"),
        (r"\bopen championship\b|\bthe open\b", 95, "Major"),
        (r"\bplayers championship\b",     85, "THE PLAYERS Championship"),
        (r"\btour championship\b",        85, "FedEx Cup finale"),
        (r"st jude|bmw championship",     75, "FedEx Cup Playoffs"),
        (r"pebble beach|genesis invitational|cadillac championship|"
         r"arnold palmer invitational|rbc heritage|memorial tournament|"
         r"truist championship|travelers championship",
                                          70, "Signature event"),
        (r"\bwyndham championship\b",     60, "Final event before the playoffs"),
    ],
    "lpga": [
        (r"chevron championship|women'?s open|women'?s pga championship|"
         r"evian championship",           90, "Major"),
        (r"cme group tour championship",  70, "Tour Championship"),
    ],
}
SIGNATURE_PURSE = 20_000_000
DEFAULT_SCORE = 35


def get_json(urls, params=None, quiet=False):
    """Try each URL with each user-agent variant. Return parsed JSON, or None if
    ESPN refused everything (and say exactly what happened unless quiet)."""
    attempts = []
    for url in urls:
        for agent in list(_AGENTS):
            headers = {"User-Agent": agent} if agent else {}
            label = f"{url.split('/')[2]} ({'custom' if agent else 'default'} user agent)"
            try:
                response = requests.get(url, params=params, headers=headers, timeout=30)
            except requests.exceptions.RequestException as error:
                attempts.append(f"{label}: {type(error).__name__}")
                continue
            if not response.ok:
                attempts.append(f"{label}: HTTP {response.status_code}")
                continue
            try:
                data = response.json()
            except ValueError:
                attempts.append(f"{label}: HTTP {response.status_code} but the reply wasn't JSON")
                continue
            _AGENTS.sort(key=lambda a: a != agent)      # remember what worked
            return data
    if not quiet:
        print("ESPN refused every attempt:")
        for line in attempts:
            print("   ", line)
    return None


def clean_name(name):
    text = (name or "").lower().replace(".", "").replace("\u2019", "'")
    return re.sub(r"\s+", " ", text).strip()


def rate_event(tour, name, purse=None):
    """Return (importance 0-100, label) for an event."""
    text = clean_name(name)
    for pattern, score, label in EVENT_TIERS.get(tour, []):
        if re.search(pattern, text):
            return score, label
    if purse and purse >= SIGNATURE_PURSE:
        return 70, "Signature-level purse"
    return DEFAULT_SCORE, "Regular event"


def parse_purse(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    digits = re.sub(r"[^0-9.]", "", str(value))
    return float(digits) if digits else None


def parse_to_par(value):
    """'-4' -> -4, 'E' -> 0, '+2' -> 2, anything else -> None."""
    if isinstance(value, dict):
        value = value.get("displayValue")
    if value is None:
        return None
    text = str(value).strip().upper().replace("\u2212", "-")
    if text in ("E", "EVEN"):
        return 0
    try:
        return int(text.replace("+", ""))
    except ValueError:
        return None


def parse_rounds(competitor):
    """One entry per round: its score to par and how many holes were played."""
    rounds = []
    for number, line in enumerate(competitor.get("linescores") or [], start=1):
        holes = [h for h in (line.get("linescores") or []) if h.get("value") is not None]
        to_par = parse_to_par(line.get("displayValue"))
        count = len(holes)
        if not count and to_par is not None and (line.get("value") or 0) > 0:
            count = 18      # round score present but no hole detail
        rounds.append({"period": line.get("period") or number,
                       "to_par": to_par, "holes": count})
    return rounds


def setup_tables(cursor):
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS golf_events (
            event_id TEXT PRIMARY KEY, tour TEXT, name TEXT,
            start_date TEXT, end_date TEXT, state TEXT, round INTEGER,
            purse REAL, importance_score INTEGER, importance_reason TEXT,
            last_updated TEXT)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS golf_players (
            event_id TEXT, athlete_id TEXT, name TEXT, order_pos INTEGER,
            to_par INTEGER, rounds TEXT, last_updated TEXT,
            PRIMARY KEY (event_id, athlete_id))
    """)


UPSERT_EVENT = """
    INSERT INTO golf_events (event_id, tour, name, start_date, end_date, state,
        round, purse, importance_score, importance_reason, last_updated)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(event_id) DO UPDATE SET
        name = excluded.name,
        start_date = COALESCE(NULLIF(excluded.start_date, ''), start_date),
        end_date = COALESCE(NULLIF(excluded.end_date, ''), end_date),
        state = COALESCE(excluded.state, state),
        round = COALESCE(excluded.round, round),
        purse = COALESCE(excluded.purse, purse),
        importance_score = excluded.importance_score,
        importance_reason = excluded.importance_reason,
        last_updated = excluded.last_updated
"""


def save_calendar_item(cursor, tour, item, now):
    if not isinstance(item, dict) or not item.get("id"):
        return 0
    name = item.get("label") or item.get("name")
    score, label = rate_event(tour, name)
    cursor.execute(UPSERT_EVENT, (
        f"{tour}:{item['id']}", tour, name,
        (item.get("startDate") or "")[:10], (item.get("endDate") or "")[:10],
        None, None, None, score, label, now))
    return 1


def save_event(cursor, tour, event, now):
    competition = (event.get("competitions") or [{}])[0]
    status = event.get("status") or {}
    comp_status = competition.get("status") or {}
    state = (status.get("type") or {}).get("state") or (comp_status.get("type") or {}).get("state")
    round_no = status.get("period") or comp_status.get("period")
    purse = parse_purse(event.get("purse") or competition.get("purse"))
    name = event.get("name") or event.get("shortName")
    score, label = rate_event(tour, name, purse)
    event_id = f"{tour}:{event['id']}"

    cursor.execute(UPSERT_EVENT, (
        event_id, tour, name, (event.get("date") or "")[:10],
        (event.get("endDate") or "")[:10], state, round_no, purse,
        score, label, now))

    saved = 0
    competitors = competition.get("competitors") or []
    if competitors:
        cursor.execute("DELETE FROM golf_players WHERE event_id = ?", (event_id,))
    for comp in competitors:
        athlete = comp.get("athlete") or {}
        player = athlete.get("displayName") or athlete.get("fullName") or athlete.get("shortName")
        if not player:
            continue
        cursor.execute(
            "INSERT OR REPLACE INTO golf_players VALUES (?,?,?,?,?,?,?)",
            (event_id, str(athlete.get("id") or comp.get("id")), player,
             comp.get("order"), parse_to_par(comp.get("score")),
             json.dumps(parse_rounds(comp)), now))
        saved += 1
    return saved


def collect_tour(cursor, tour, now):
    data = get_json([f"{BASE}/{tour}/scoreboard", f"{WEB_BASE}/{tour}/scoreboard"])
    if data is None:
        print(f"{tour}: skipped (ESPN did not answer)")
        return

    calendar_count = 0
    for league in data.get("leagues") or []:
        for item in league.get("calendar") or []:
            calendar_count += save_calendar_item(cursor, tour, item, now)

    events = data.get("events") or []
    players = sum(save_event(cursor, tour, event, now) for event in events if event.get("id"))
    print(f"{tour}: {calendar_count} calendar events, {len(events)} current, {players} players")


def main():
    connection = sqlite3.connect(DATABASE, timeout=60)
    cursor = connection.cursor()
    setup_tables(cursor)
    now = datetime.now(timezone.utc).isoformat()
    for tour in TOURS:
        try:
            collect_tour(cursor, tour, now)
        except (requests.exceptions.RequestException, ValueError) as error:
            print(f"{tour} failed:", error)
        connection.commit()
    connection.close()


if __name__ == "__main__":
    main()