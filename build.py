"""Cloud run: refresh data, write the web app's JSON files, send alerts once a day."""
import json, os, subprocess, sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE / "radar_widget"), str(HERE)]

def export():
    import widget_app as w
    now = datetime.now(w.TIMEZONE)
    golf = w.golf_today()
    for name, show_all in (("today.json", False), ("today-all.json", True)):
        games, hidden = w.todays_games(show_all)
        data = {"updated": w.clock(now.strftime("%H:%M")), "games": games, "hidden": hidden, "golf": golf}
        (HERE / "site" / name).write_text(json.dumps(data))

def alerts():
    if not os.getenv("NTFY_TOPIC"):
        return
    marker = HERE / "sent.json"
    sent = json.loads(marker.read_text()) if marker.exists() else {}
    now = datetime.now(__import__("widget_app").TIMEZONE)
    today = now.date().isoformat()
    # time windows, not exact times, because scheduled cloud runs can start late
    for name, start, end, args in (("morning", 9, 13, []), ("golf", 22, 24, ["--golf-recap"])):
        if start <= now.hour < end and sent.get(name) != today:
            if subprocess.run([sys.executable, "digest.py", *args], cwd=HERE).returncode == 0:
                sent[name] = today
                marker.write_text(json.dumps(sent))

if __name__ == "__main__":
    import sqlite3
    db = sqlite3.connect(HERE / "sports_radar.db")     # a new cloud copy starts with no database
    db.execute("""CREATE TABLE IF NOT EXISTS upcoming_events (
        event_id TEXT PRIMARY KEY, event_name TEXT, league_id TEXT, league_name TEXT,
        season TEXT, home_team TEXT, away_team TEXT, event_date TEXT, event_time TEXT,
        event_timestamp TEXT, event_status TEXT, provider TEXT, last_updated TEXT)""")
    db.commit()
    db.close()
    subprocess.run([sys.executable, "refresh.py"], cwd=HERE, check=True)
    export()
    import upcoming
    upcoming.export()
    alerts()
