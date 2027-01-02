"""Send today's most important games to your phone via ntfy.sh.

Setup: add a line like this to your .env file
    NTFY_TOPIC=sports-radar-your-own-random-words
Then install the free ntfy app on your phone and subscribe to that topic.

python digest.py            send today's important games (score >= MIN_SCORE)
python digest.py --preview  send today's top games, ignoring the score cutoff
python digest.py --test     send a test message
python digest.py --golf-recap   send tonight's golf round recap (scheduled 10 PM)
"""
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

try:
    import golf_digest
except ImportError:          # golf files not installed; digest works without them
    golf_digest = None

try:
    import tiers
except ImportError:          # tiers.py not installed: everything is treated as a big league
    tiers = None

HERE = Path(__file__).parent
load_dotenv(HERE / ".env")

DATABASE = HERE / "sports_radar.db"
TIMEZONE = ZoneInfo("America/Chicago")
MIN_SCORE = 55      # only games at or above this importance
MAX_GAMES = 25      # most games in one morning alert (best scores across all leagues)
QUIET_MAX = 10      # quiet days (nothing reaches MIN_SCORE): send this many of the best big-league games
SMALL_MAX = 40      # most smaller-league matches in one alert (they are all shown unless this is hit)
MESSAGE_LIMIT = 3800  # ntfy messages max out near 4 KB; longer alerts are split into several messages
TOPIC = os.getenv("NTFY_TOPIC")

LEAGUE_ICONS = {
    "NFL": "\U0001F3C8", "College Football": "\U0001F3C8",
    "NBA": "\U0001F3C0", "College Basketball": "\U0001F3C0",
    "MLB": "\u26BE", "NHL": "\U0001F3D2",
    "MLS": "\u26BD", "Premier League": "\u26BD", "Champions League": "\U0001F3C6",
    "World Cup": "\U0001F30D", "Gold Cup": "\u26BD", "Concacaf Champions Cup": "\u26BD",
    "World Baseball Classic": "\u26BE",
    "VNL Men": "\U0001F3D0", "VNL Women": "\U0001F3D0",
    "Valorant": "\U0001F3AF", "Call of Duty": "\U0001F3AE", "Rocket League": "\U0001F680",
}


def send(title, body, priority="default"):
    if not TOPIC:
        print("ERROR: add NTFY_TOPIC=your-topic-name to your .env file")
        sys.exit(1)
    data = body.encode("utf-8")
    if len(data) > 3900:       # ntfy messages max out near 4 KB: cut at a block boundary
        cut = body.encode("utf-8")[:3900].decode("utf-8", "ignore")
        body = cut[:cut.rfind("\n\n")].rstrip() + "\n\n\u2026 (trimmed)"
    response = requests.post(
        f"https://ntfy.sh/{TOPIC}",
        data=body.encode("utf-8"),
        headers={"Title": title, "Priority": priority, "Tags": "trophy"},
        timeout=20,
    )
    response.raise_for_status()
    print("Sent:", title)


def fmt_time(t):
    if not t:
        return "TBD"
    h, m = int(t[:2]), int(t[3:5])
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def format_game(t, home, away, score, reason):
    score = score or 0
    flag = "\U0001F525" if score >= 75 else "\u2B50" if score >= 60 else "\u2022"
    # reason looks like "#9 Texans at #6 Steelers - both teams on the bubble"
    matchup, _, note = (reason or f"{away} at {home}").partition(" - ")
    lines = [f"{flag} {score} \u00B7 {fmt_time(t)}", matchup]
    if note:
        lines.append(note[0].upper() + note[1:])
    return "\n".join(lines)


def digest_sections(games):
    """games: rows already sorted best-first. One text section per league; leagues
    appear in order of their best game, games within a league by score."""
    by_league = {}
    for league, t, home, away, score, reason in games:
        by_league.setdefault(league, []).append(
            format_game(t, home, away, score, reason))

    sections = []
    for league, items in by_league.items():
        icon = LEAGUE_ICONS.get(league, "\U0001F3DF")
        sections.append(f"{icon} {league.upper()}\n" + "\n\n".join(items))
    return sections


def format_digest(games):
    return "\n\n\n".join(digest_sections(games))


def _size(text):
    return len(text.encode("utf-8"))


def split_section(section, limit):
    """Break one oversized section between games (never mid-game), repeating its header."""
    if _size(section) <= limit:
        return [section]
    header = section.split("\n", 1)[0]
    chunks, current = [], ""
    for piece in section.split("\n\n"):
        joined = f"{current}\n\n{piece}" if current else piece
        if _size(joined) <= limit:
            current = joined
            continue
        if current:
            chunks.append(current)
        current = f"{header} (cont.)\n{piece}" if chunks else piece
    if current:
        chunks.append(current)
    return chunks


def pack(sections, limit=MESSAGE_LIMIT):
    """Group sections into as few messages as possible, each under the size limit."""
    messages, current = [], ""
    for section in sections:
        for piece in split_section(section, limit):
            joined = f"{current}\n\n\n{piece}" if current else piece
            if _size(joined) <= limit:
                current = joined
            else:
                if current:
                    messages.append(current)
                current = piece
    if current:
        messages.append(current)
    return messages


def send_all(title, sections):
    """Send the sections as one notification, or as numbered parts if they don't fit."""
    messages = pack(sections)
    for body in messages:
        print(body, "\n")
    if len(messages) == 1:
        send(title, messages[0])
        return
    # newest notification shows on top, so send the last part first: part 1 ends up on top
    for number in range(len(messages), 0, -1):
        send(f"{title} ({number}/{len(messages)})", messages[number - 1])
        time.sleep(1)


def _small_names():
    return list(tiers.SMALL_LEAGUES) if tiers else []


def _query(today, small, min_score, limit):
    names = _small_names()
    marks = ",".join("?" * len(names)) or "''"
    side = "IN" if small else "NOT IN"
    rows = sqlite3.connect(DATABASE).execute(
        f"""
        SELECT league_name, MIN(event_time), home_team, away_team,
               MAX(importance_score), MAX(importance_reason)
        FROM upcoming_events
        WHERE event_date = ? AND league_name {side} ({marks})
        GROUP BY league_name, event_date, home_team, away_team
        HAVING COALESCE(MAX(importance_score), 0) >= ?
        ORDER BY COALESCE(MAX(importance_score), 0) DESC, MIN(event_time)
        LIMIT ?
        """, (today, *names, min_score, limit)).fetchall()
    return rows


def todays_top_games(min_score=MIN_SCORE):
    """BIG leagues: only the most important games (cutoff and cap above)."""
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
    return _query(today, small=False, min_score=min_score, limit=MAX_GAMES)


def todays_small_games():
    """SMALL leagues (esports, volleyball...): every match today, best first."""
    if not tiers:
        return []
    today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
    return _query(today, small=True, min_score=40, limit=SMALL_MAX)


SMALL_HEADER = "\u2501\u2501 SMALLER LEAGUES: every match, best first \u2501\u2501"


def small_sections(rows):
    sections = digest_sections(rows)
    if sections:
        sections[0] = SMALL_HEADER + "\n\n" + sections[0]
    return sections


def golf_blocks(mode, preview):
    """Every golf event in progress, most important first; minor events get a short block."""
    if golf_digest is None:
        return []
    return golf_digest.golf_blocks(mode, 0, compact_below=MIN_SCORE)


def main():
    if "--test" in sys.argv:
        send("Sports Radar test", "If you can read this, notifications work.")
        return

    preview = "--preview" in sys.argv
    day = datetime.now(TIMEZONE).strftime("%a %b %d")
    prefix = "[Preview] " if preview else ""

    # Evening run (10 PM): only the golf round that just finished
    if "--golf-recap" in sys.argv:
        blocks = golf_blocks("evening", preview)
        if not blocks:
            print("No golf to report tonight.")
            return
        send_all(f"{prefix}{day}: golf recap", blocks)
        return

    # Morning run (9 AM): today's games, then golf standings entering the day
    games = todays_top_games(0 if preview else MIN_SCORE)
    quiet = False
    if not games:       # nothing reached the cutoff: send the best of what there is
        games = todays_top_games(0)[:QUIET_MAX]
        quiet = bool(games)
    small = todays_small_games()
    blocks = golf_blocks("morning", preview)
    if not games and not small and not blocks:
        print("No games found for today, nothing sent.")
        return

    sections = (digest_sections(games) if games else []) + small_sections(small) + blocks
    parts = []
    if games:
        kind = "lower-stakes game" if quiet else "big game"
        parts.append(f"{len(games)} {kind}" + ("" if len(games) == 1 else "s"))
    if small:
        parts.append(f"{len(small)} smaller-league match" + ("" if len(small) == 1 else "es"))
    if blocks:
        parts.append("golf")
    send_all(f"{prefix}{day}: " + " + ".join(parts), sections)


if __name__ == "__main__":
    main()
