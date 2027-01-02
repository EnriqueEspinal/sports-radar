import time
import sqlite3
import requests

from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DATABASE = Path(__file__).parent / "sports_radar.db"   # same file no matter where you run from
TIMEZONE = ZoneInfo("America/Chicago")
DAYS_AHEAD = 14

BASE = "https://site.api.espn.com/apis/site/v2/sports"

# key: (display name, ESPN path, extra params)
LEAGUES = {
    "NFL":   ("NFL",              "football/nfl", {}),
    "NBA":   ("NBA",              "basketball/nba", {}),
    "MLB":   ("MLB",              "baseball/mlb", {}),
    "NHL":   ("NHL",              "hockey/nhl", {}),
    "WNBA":  ("WNBA",             "basketball/wnba", {}),
    "NCAAF": ("College Football", "football/college-football", {"groups": 80}),
    "NCAAB": ("College Basketball", "basketball/mens-college-basketball", {"groups": 50}),
    "MLS":   ("MLS",              "soccer/usa.1", {}),
    "EPL":   ("Premier League",   "soccer/eng.1", {}),
    "UCL":   ("Champions League", "soccer/uefa.champions", {}),
    "WC":    ("World Cup",              "soccer/fifa.world",                {}),
    "GOLD":  ("Gold Cup",               "soccer/concacaf.gold",             {}),
    "CCC":   ("Concacaf Champions Cup", "soccer/concacaf.champions",        {}),
    "WBC":   ("World Baseball Classic", "baseball/world-baseball-classic",  {}),
}

# Comment out any you don't want
ENABLED = ["NFL", "NBA", "MLB", "NHL", "MLS", "EPL", "UCL", "NCAAF", "NCAAB",
           "WC", "GOLD", "CCC", "WBC"]


def ensure_columns(cursor):
    cursor.execute("CREATE TABLE IF NOT EXISTS game_detail (league TEXT, day TEXT, home TEXT, detail TEXT, PRIMARY KEY (league, day, home))")
    cursor.execute("CREATE TABLE IF NOT EXISTS game_scores (league TEXT, day TEXT, home TEXT, away TEXT, hs TEXT, aws TEXT, state TEXT, PRIMARY KEY (league, day, home, away))")
    cursor.execute("CREATE TABLE IF NOT EXISTS full_fetch (id INTEGER PRIMARY KEY, at REAL)")
    """Add the event_stage column (round name) if the table doesn't have it yet."""
    cursor.execute("CREATE TABLE IF NOT EXISTS team_logos (league TEXT, team TEXT, logo TEXT, abbr TEXT, PRIMARY KEY (league, team))")
    try:
        cursor.execute("ALTER TABLE upcoming_events ADD COLUMN event_stage TEXT")
    except sqlite3.OperationalError:
        pass  # already there


def stage_text(event, competition):
    """Gather every field where ESPN might name the round (group, playoff round,
    series score...). importance.py reads this to tell playoff games from regular ones."""
    season = event.get("season") or {}
    season_type = season.get("type")
    if isinstance(season_type, dict):
        season_type = season_type.get("type") or season_type.get("id")
    comp_type = competition.get("type") or {}
    parts = [
        event.get("name"),
        event.get("shortName"),
        season.get("slug"),
        "post-season" if str(season_type) == "3" else None,
        (event.get("week") or {}).get("text"),
        comp_type.get("text"),
        comp_type.get("abbreviation"),
    ]
    for note in competition.get("notes") or []:
        parts.append(note.get("headline"))
    series = competition.get("series")
    if isinstance(series, dict):
        parts += [series.get("title"), series.get("summary")]
        if series.get("totalCompetitions"):
            parts.append(f"best of {series['totalCompetitions']}")
    return " | ".join(str(p) for p in parts if p)


def collect_league(cursor, key, today, end):
    label, path, extra = LEAGUES[key]
    print(f"\n--- {label} ---")

    events = {}
    day = today
    while day <= end:
        params = {"dates": f"{day:%Y%m%d}"}
        params.update(extra)

        response = requests.get(
            f"{BASE}/{path}/scoreboard", params=params, timeout=20
        )
        if not response.ok:
            print(f"{day}: HTTP {response.status_code}", response.text[:150])
        else:
            for info in response.json().get("leagues") or []:
                if info.get("logos"):      # league logo, saved with a blank team name
                    cursor.execute("INSERT OR REPLACE INTO team_logos VALUES (?,?,?,?)",
                                   (label, "", info["logos"][-1 if "dark" in str(info["logos"][-1].get("rel")) else 0]["href"], ""))
            for event in response.json().get("events", []):
                if event.get("id"):
                    events[event["id"]] = event  # dedupes across days
        day += timedelta(days=1)
        time.sleep(0.3)

    print("Games returned:", len(events))

    saved = 0
    for event_id, event in events.items():
        try:
            utc_dt = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        local_dt = utc_dt.astimezone(TIMEZONE)

        competition = (event.get("competitions") or [{}])[0]
        home = away = "Unknown"
        for team in competition.get("competitors") or []:
            name = (team.get("team") or {}).get("displayName") or "Unknown"
            info = team.get("team") or {}
            if info.get("logo"):
                cursor.execute("INSERT OR REPLACE INTO team_logos VALUES (?,?,?,?)",
                               (label, name, info["logo"], info.get("abbreviation")))
            if team.get("homeAway") == "home":
                home = name
            elif team.get("homeAway") == "away":
                away = name

        status = ((event.get("status") or {}).get("type") or {}).get("description")
        state = ((event.get("status") or {}).get("type") or {}).get("state")
        cursor.execute("INSERT OR REPLACE INTO game_detail VALUES (?,?,?,?)", (label, local_dt.strftime("%Y-%m-%d"), home,
                       ((event.get("status") or {}).get("type") or {}).get("shortDetail")))
        points = {c.get("homeAway"): c.get("score") for c in competition.get("competitors") or []}
        cursor.execute("INSERT OR REPLACE INTO game_scores VALUES (?,?,?,?,?,?,?)",
                       (label, local_dt.strftime("%Y-%m-%d"), home, away, points.get("home"), points.get("away"), state))
        season = (event.get("season") or {}).get("year")

        cursor.execute(
            """
            INSERT INTO upcoming_events (
                event_id, event_name, league_id, league_name, season,
                home_team, away_team, event_date, event_time,
                event_timestamp, event_status, provider, last_updated,
                event_stage
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                event_name = excluded.event_name,
                league_id = excluded.league_id,
                league_name = excluded.league_name,
                season = excluded.season,
                home_team = excluded.home_team,
                away_team = excluded.away_team,
                event_date = excluded.event_date,
                event_time = excluded.event_time,
                event_timestamp = excluded.event_timestamp,
                event_status = excluded.event_status,
                provider = excluded.provider,
                last_updated = excluded.last_updated,
                event_stage = excluded.event_stage
            """,
            (
                f"ESPN-{key}:{event_id}",
                f"{home} vs {away}",
                f"ESPN-{key}:{path}",
                label,
                str(season) if season is not None else None,
                home,
                away,
                local_dt.strftime("%Y-%m-%d"),
                local_dt.strftime("%H:%M:%S"),
                str(int(utc_dt.timestamp())),
                status,
                "ESPN",
                datetime.now(timezone.utc).isoformat(),
                stage_text(event, competition),
            ),
        )
        saved += 1

    print("Saved:", saved)
    return saved


def main():
    today = datetime.now(TIMEZONE).date()
    end = today + timedelta(days=DAYS_AHEAD)

    print("=" * 45)
    print("UNIVERSAL SPORTS RADAR - ESPN COLLECTOR")
    print("=" * 45)
    print(f"Window: {today} to {end}")

    connection = sqlite3.connect(DATABASE, timeout=60)
    cursor = connection.cursor()
    ensure_columns(cursor)
    connection.commit()
    total = 0

    # Fetching two weeks is slow, so do it every 3 hours. In between, only yesterday and today (results).
    last = cursor.execute("SELECT at FROM full_fetch WHERE id = 1").fetchone()
    full = not last or time.time() - last[0] > 3 * 3600
    if full:
        cursor.execute("INSERT OR REPLACE INTO full_fetch VALUES (1, ?)", (time.time(),))
    else:
        end = today
    today -= timedelta(days=1)          # late games finish after midnight
    connection.commit()

    for key in ENABLED:
        try:
            saved = collect_league(cursor, key, today, end)
            connection.commit()     # save now and release the lock
            total += saved
        except requests.exceptions.RequestException as error:
            connection.rollback()
            print(f"{key} failed:", error)
        except (sqlite3.Error, ValueError) as error:
            connection.rollback()
            print(f"{key} error:", error)
        time.sleep(0.5)

    connection.commit()
    connection.close()

    print("\n" + "=" * 45)
    print("COLLECTION COMPLETE, total saved:", total)


if __name__ == "__main__":
    main()
