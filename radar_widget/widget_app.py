"""Phone widget for the Sports Radar. It is separate from the main project and only READS its database.

Put this folder inside UniversalSportsRadar, then run:   python widget_app.py
and open the address it prints on your phone (same Wi-Fi). It shows only TODAY's games.
"""
import json
import socket
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, request, send_from_directory

HERE = Path(__file__).parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))                      # reuse the main project's golf and tier code, read-only
DATABASE = next((p for p in (PROJECT / "sports_radar.db", HERE / "sports_radar.db") if p.exists()),
                PROJECT / "sports_radar.db")
TIMEZONE = ZoneInfo("America/Chicago")
MIN_SCORE, MAX_BIG = 55, 25                           # same cutoffs as the 9 AM alert (digest.py)
PORT = 5003

try:
    import tiers
    SMALL = set(tiers.SMALL_LEAGUES)
except ImportError:
    SMALL = set()
try:
    import golf_digest
except ImportError:
    golf_digest = None

app = Flask(__name__)


def connect():
    return sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)


def clock(hms):
    if not hms:
        return "TBD"
    h, m = int(hms[:2]), int(hms[3:5])
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def status_of(text):
    t = (text or "").lower()
    if any(w in t for w in ("final", "finish", "complete", "ended", "full time", "full-time")):
        return "final"
    if any(w in t for w in ("progress", "running", "live", "half", "period", "quarter", "inning", "delay")):
        return "live"
    return "upcoming"


def todays_games(show_all):
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
    rows = connect().execute(
        "SELECT league_name, MIN(event_time), home_team, away_team, MAX(importance_score), "
        "MAX(importance_reason), MAX(event_status), MAX(provider) FROM upcoming_events "
        "WHERE event_date = ? GROUP BY league_name, event_date, home_team, away_team", (today,)).fetchall()
    games = []
    for league, when, home, away, score, reason, status, provider in rows:
        games.append({"l": league, "t": "small" if league in SMALL else "big", "h": home, "a": away,
                      "time": clock(when), "sort": when or "", "s": score or 0,
                      "r": reason.split(" - ", 1)[1] if reason and " - " in reason else (reason or ""),
                      "vs": provider == "PandaScore", "st": status_of(status)})
    big = sorted((g for g in games if g["t"] == "big"), key=lambda g: (-g["s"], g["sort"]))
    small = sorted((g for g in games if g["t"] == "small"), key=lambda g: (-g["s"], g["sort"]))
    shown_big = big if show_all else [g for g in big if g["s"] >= MIN_SCORE][:MAX_BIG]
    return shown_big + small, len(big) - len(shown_big)


def golf_today():
    if golf_digest is None:
        return []
    today = datetime.now(TIMEZONE).date()
    today_s, yday_s = today.isoformat(), (today - timedelta(days=1)).isoformat()
    con = connect()
    try:
        events = con.execute("SELECT event_id, name, start_date, end_date, state, importance_score, importance_reason "
                             "FROM golf_events WHERE state IS NOT NULL ORDER BY importance_score DESC").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for event_id, name, start, end, state, score, label in events:
        live = state == "in" and (not end or end >= yday_s)
        if not (live or (state == "post" and end in (today_s, yday_s)) or (state == "pre" and start == today_s)):
            continue
        players = [{"name": n, "rounds": json.loads(r or "[]")} for n, r in
                   con.execute("SELECT name, rounds FROM golf_players WHERE event_id = ?", (event_id,))]
        number = golf_digest.current_round(players)
        entry = {"name": name, "s": score or 0, "tag": label or "", "rows": [], "note": ""}
        if state == "pre" or not number:
            entry["status"] = "Starts today"
        else:
            done = golf_digest.round_complete(players, number)
            board, moves = golf_digest.movement(players, number)
            entry["status"] = ("Final" if state == "post" else
                               f"Round {number + 1} today, standings entering the day" if done else f"Round {number} in progress")
            limit = 8 if (score or 0) >= MIN_SCORE else 5
            entry["rows"] = [[r["pos"], r["name"], golf_digest.fmt_score(r["total"]), (moves.get(r["name"]) or (None, None))[0]]
                             for r in board if r["rank"] <= 10][:limit]
            if (score or 0) >= MIN_SCORE:
                entry["note"] = golf_digest.hunt_line(board) or ""
        out.append(entry)
    return out


@app.route("/")
def index():
    return send_from_directory(HERE, "index.html")


@app.route("/api/today")
def today():
    try:
        games, hidden = todays_games(request.args.get("all") == "1")
        golf = golf_today()
    except sqlite3.Error as error:
        return jsonify({"error": str(error)}), 500
    now = datetime.now(TIMEZONE)
    reply = jsonify({"updated": clock(now.strftime("%H:%M")), "games": games, "hidden": hidden, "golf": golf})
    reply.headers["Cache-Control"] = "no-store"
    return reply


def lan_address():
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        return probe.getsockname()[0]
    except OSError:
        return "your-mac-address"


if __name__ == "__main__":
    print(f"Reading {DATABASE}")
    print(f"On this Mac:   http://127.0.0.1:{PORT}")
    print(f"On your phone: http://{lan_address()}:{PORT}   (same Wi-Fi)")
    app.run(host="0.0.0.0", port=PORT, debug=False)