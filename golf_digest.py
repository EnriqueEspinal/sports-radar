"""Golf sections for the push notification.

Morning  = standings entering the day, who is in the hunt, cut line, FedEx bubble.
Evening  = the round just played: start-of-day vs end-of-day standings and how far
           each player moved, plus the same hunt / cut / bubble notes.

Standings at the START of a round are rebuilt from each player's earlier round
scores, so no overnight snapshots are needed.
"""
import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import golf_collector
from golf_collector import clean_name

HERE = Path(__file__).parent
DATABASE = HERE / "sports_radar.db"
TIMEZONE = ZoneInfo("America/Chicago")

MIN_GOLF_SCORE = 55     # only events rated at least this important
TOP_N = 10              # rows in each standings list
HUNT_SHOTS = 3          # "in the hunt" = within this many shots of the lead
HUNT_MAX = 8
CUT_WINDOW = 2          # show players within this many shots of the cut line

# (pattern, number of players who make the cut: top N and ties)
CUT_RULES = [
    (r"\bmasters\b", 50), (r"\bus open\b", 60), (r"\bpga championship\b", 70),
    (r"\bopen championship\b|\bthe open\b", 70),
    (r"\bplayers championship\b", 65), (r"\bwyndham championship\b", 65),
]
# (pattern, FedEx Cup rank that gets through, what getting through means)
BUBBLES = [
    (r"\bwyndham championship\b", 70, "make the FedEx Cup Playoffs"),
    (r"st jude", 50, "reach the BMW Championship"),
    (r"bmw championship", 30, "reach the Tour Championship"),
]
FEDEX_URLS = [
    "https://site.web.api.espn.com/apis/v2/sports/golf/pga/standings",
    "https://site.api.espn.com/apis/v2/sports/golf/pga/standings",
]


# ------------------------------------------------------------------ helpers
def fmt_score(n):
    return "E" if n == 0 else f"{n:+d}"


def pos_label(rank, tied):
    return f"T{rank}" if tied else str(rank)


def arrow(move):
    if move is None:
        return ""
    return f"\u25B2{move}" if move > 0 else f"\u25BC{-move}" if move < 0 else "\u2013"


def rank_table(totals):
    """{name: total} -> {name: (rank, tied)}; lower total is better."""
    values = list(totals.values())
    return {name: (1 + sum(v < t for v in values), values.count(t) > 1)
            for name, t in totals.items()}


def round_info(player, number):
    for info in player["rounds"]:
        if info["period"] == number:
            return info
    return None


def holes_in(player, number):
    info = round_info(player, number)
    return info["holes"] if info else 0


def total_through(player, number):
    total = 0
    for k in range(1, number + 1):
        info = round_info(player, k)
        if not info or info["to_par"] is None:
            return None
        total += info["to_par"]
    return total


def current_round(players):
    rounds = [i["period"] for p in players for i in p["rounds"] if i["holes"] > 0]
    return max(rounds, default=0)


def round_complete(players, number):
    started = [p for p in players if holes_in(p, number) > 0]
    done = [p for p in started if holes_in(p, number) >= 18]
    return bool(started) and len(done) >= 0.95 * len(started)


def leaderboard(players, number):
    """Everyone who played round `number`, ranked on their total through it."""
    rows = []
    for p in players:
        total = total_through(p, number)
        if holes_in(p, number) > 0 and total is not None:
            rows.append({"name": p["name"], "total": total})
    ranks = rank_table({r["name"]: r["total"] for r in rows})
    for r in rows:
        r["rank"], r["tied"] = ranks[r["name"]]
        r["pos"] = pos_label(r["rank"], r["tied"])
    return sorted(rows, key=lambda r: (r["rank"], r["name"]))


def movement(players, number):
    """Start-of-day vs end-of-day rank for round `number` (None before round 2)."""
    end = leaderboard(players, number)
    if number <= 1:
        return end, {}
    names = {r["name"] for r in end}
    start_totals = {p["name"]: total_through(p, number - 1)
                    for p in players if p["name"] in names}
    start_totals = {n: t for n, t in start_totals.items() if t is not None}
    start = rank_table(start_totals)
    moves = {}
    for r in end:
        if r["name"] in start:
            s_rank, s_tied = start[r["name"]]
            moves[r["name"]] = (s_rank - r["rank"], pos_label(s_rank, s_tied))
    return end, moves


def key(name):
    text = unicodedata.normalize("NFKD", name or "")
    return re.sub(r"[^a-z]", "", "".join(c for c in text if not unicodedata.combining(c)).lower())


# --------------------------------------------------------------- text blocks
def standings_lines(board, moves=None):
    shown = [r for r in board if r["rank"] <= TOP_N][:TOP_N + 4]
    lines = []
    for r in shown:
        line = f"{r['pos']:>3}  {r['name']} ({fmt_score(r['total'])})"
        if moves and r["name"] in moves:
            move, start_pos = moves[r["name"]]
            line += f"   {start_pos} \u2192 {r['pos']}  {arrow(move)}"
        lines.append(line)
    return lines


def biggest_mover(board, moves):
    risers = [(moves[r["name"]][0], r, moves[r["name"]][1])
              for r in board if r["name"] in moves and r["rank"] <= 25]
    if not risers:
        return None
    move, row, start_pos = max(risers, key=lambda x: x[0])
    if move < 3:
        return None
    return f"Biggest climb: {row['name']} {arrow(move)} ({start_pos} \u2192 {row['pos']}, {fmt_score(row['total'])})"


def hunt_line(board):
    if not board:
        return None
    lead = board[0]["total"]
    group = [r for r in board if r["total"] <= lead + HUNT_SHOTS]
    if len(group) < 2:
        return None
    parts = []
    for r in group[:HUNT_MAX]:
        gap = r["total"] - lead
        parts.append(f"{r['name']} {fmt_score(r['total'])}" + (f" ({gap} back)" if gap else ""))
    extra = len(group) - HUNT_MAX
    return f"In the hunt (within {HUNT_SHOTS} of the lead): " + " | ".join(parts) + (
        f" | +{extra} more" if extra > 0 else "")


def cut_block(name, board):
    text = clean_name(name)
    size = next((n for pattern, n in CUT_RULES if re.search(pattern, text)), None)
    if not size or len(board) <= size:
        return None
    totals = sorted(r["total"] for r in board)
    line = totals[size - 1]
    inside = [r for r in board if r["total"] == line]
    missed = [r for r in board if line < r["total"] <= line + CUT_WINDOW]
    out = [f"Cut line: {fmt_score(line)} (top {size} and ties)"]
    if inside:
        out.append("Just inside: " + ", ".join(r["name"] for r in inside[:5])
                   + (f" +{len(inside) - 5} more" if len(inside) > 5 else ""))
    if missed:
        out.append("Just outside: " + ", ".join(
            f"{r['name']} ({fmt_score(r['total'])})" for r in missed[:5])
            + (f" +{len(missed) - 5} more" if len(missed) > 5 else ""))
    return "\n".join(out)


def collect_entries(node, out):
    if isinstance(node, dict):
        entries = node.get("entries")
        if isinstance(entries, list) and entries and isinstance(entries[0], dict):
            out.extend(entries)
            return
        for value in node.values():
            collect_entries(value, out)
    elif isinstance(node, list):
        for item in node:
            collect_entries(item, out)


def describe_standings(data):
    """A short, readable summary of a standings reply (for diagnosing an empty result)."""
    if not isinstance(data, dict):
        return f"unexpected reply type: {type(data).__name__}"
    season = data.get("season")
    year = season.get("year") if isinstance(season, dict) else season
    offered = [x.get("year") for x in data.get("seasons") or [] if isinstance(x, dict)]
    lines = [f"season in this reply: {year} | seasons offered: {offered[:8]}"]
    children = data.get("children") or []
    lines.append(f"{len(children)} group(s) in the reply")
    for child in children[:4]:
        entries = (child.get("standings") or {}).get("entries") or []
        lines.append(f"  group {child.get('name')!r}: {len(entries)} entries, keys {list(child)[:6]}")
    return "\n".join(lines)


def fedex_standings(debug=False, season=None):
    """[(rank, name, points)] from ESPN's FedEx Cup standings, or [] if unavailable."""
    params = {"season": season} if season else None
    data = golf_collector.get_json(FEDEX_URLS, params=params, quiet=not debug)
    if data is None:
        return []
    entries = []
    collect_entries(data, entries)
    rows = []
    for position, entry in enumerate(entries, start=1):
        who = entry.get("athlete") or entry.get("team") or {}
        name = who.get("displayName") or who.get("fullName")
        if not name:
            continue
        stats = {s.get("name"): s.get("value") for s in entry.get("stats") or [] if s.get("name")}
        points = next((v for k, v in stats.items() if "point" in k.lower()), None)
        rows.append((int(stats.get("rank") or position), name, points))
    if debug:
        if not rows:
            print("Got a reply but found no standings rows.")
            if entries:
                print("Entries were found but no player names. First entry's keys:", list(entries[0]))
        print(describe_standings(data))
    return sorted(rows)


def bubble_block(name, board):
    text = clean_name(name)
    rule = next(((c, m) for pattern, c, m in BUBBLES if re.search(pattern, text)), None)
    if not rule or not board:
        return None
    cutoff, meaning = rule
    standings = fedex_standings()
    if not standings:
        return None
    week = {key(r["name"]): r for r in board}
    lines = [f"FedEx Cup bubble: top {cutoff} {meaning}",
             "(season standing entering this week | this week)"]
    for rank, player, points in standings:
        if not cutoff - 4 <= rank <= cutoff + 5:
            continue
        here = week.get(key(player))
        status = f"{here['pos']} ({fmt_score(here['total'])})" if here else "not playing"
        pts = f" - {points:,.0f} pts" if isinstance(points, (int, float)) else ""
        lines.append(f"{rank:>3}. {player}{pts} | {status}")
        if rank == cutoff:
            lines.append("     - - - cut line - - -")
    return "\n".join(lines) if len(lines) > 2 else None


def extras(event, board, complete, number):
    out = []
    hunt = hunt_line(board)
    if hunt:
        out.append(hunt)
    if number == 2 and complete:
        cut = cut_block(event["name"], board)
        if cut:
            out.append(cut)
    bubble = bubble_block(event["name"], board)
    if bubble:
        out.append(bubble)
    return out


def _title(event):
    score = event.get("score")
    return f"\u26F3 {event['name'].upper()}" + (f" \u00B7 importance {score}" if score is not None else "")


def morning_block(event, players):
    title = _title(event)
    compact = event.get("compact", False)
    state = event["state"]
    if state == "pre":
        return f"{title}\nStarts today" + (f" ({len(players)} players)" if players else "")
    number = current_round(players)
    if not number:
        return None
    complete = round_complete(players, number)
    board = leaderboard(players, number)
    if state == "post":
        winner = board[0]
        lines = [title, f"Final results - {winner['name']} wins at {fmt_score(winner['total'])}"]
        lines += standings_lines(board)[:5]
        return "\n".join(lines)
    header = (f"Round {number + 1} today - standings entering the day" if complete
              else f"Round {number} in progress - live standings")
    rows = standings_lines(board)[:5] if compact else standings_lines(board)
    extra = [] if compact else extras(event, board, complete, number)
    return "\n".join([title, header] + rows) + _tail(extra)


def evening_block(event, players):
    title = _title(event)
    compact = event.get("compact", False)
    number = current_round(players)
    if not number:
        return None
    complete = round_complete(players, number)
    board, moves = movement(players, number)
    if not board:
        return None
    final = event["state"] == "post"
    label = ("Final round" if final else f"Round {number}") + (" recap" if complete else " (still in progress)")
    header = label + ("" if number == 1 else " - start of day \u2192 end of day")
    lines = [title, header]
    if final:
        lines.append(f"Winner: {board[0]['name']} ({fmt_score(board[0]['total'])})")
    lines += standings_lines(board, moves)[:5] if compact else standings_lines(board, moves)
    climb = None if compact else biggest_mover(board, moves)
    if climb:
        lines.append(climb)
    extra = [] if compact else extras(event, board, complete, number)
    return "\n".join(lines) + _tail(extra)


def _tail(parts):
    return ("\n\n" + "\n\n".join(parts)) if parts else ""


# ------------------------------------------------------------------ entry
def golf_blocks(mode, min_score=MIN_GOLF_SCORE, collect=True, compact_below=None):
    """mode is 'morning' or 'evening'. Returns a list of text blocks, most important event first.
    Events rated below compact_below get a short top-5 block (no hunt / cut / bubble notes)."""
    if collect:
        try:
            golf_collector.main()
        except Exception as error:      # never let golf break the main digest
            print("Golf collection failed:", error)

    today = datetime.now(TIMEZONE).date()
    today_s, yesterday_s = today.isoformat(), (today - timedelta(days=1)).isoformat()
    try:
        con = sqlite3.connect(DATABASE)
        rows = con.execute(
            "SELECT event_id, name, start_date, end_date, state, importance_score FROM golf_events "
            "WHERE importance_score >= ? AND state IS NOT NULL "
            "ORDER BY importance_score DESC, start_date", (min_score,)).fetchall()
    except sqlite3.OperationalError:
        return []

    blocks = []
    for event_id, name, start, end, state, score in rows:
        event = {"name": name, "state": state, "score": score,
                 "compact": compact_below is not None and (score or 0) < compact_below}
        # "in" only counts if the event hasn't ended days ago (guards against a stale state)
        live = state == "in" and (not end or end >= yesterday_s)
        if mode == "morning":
            active = live or (state == "post" and end in (today_s, yesterday_s)) \
                or (state == "pre" and start == today_s)
        else:
            active = live or (state == "post" and end == today_s)
        if not active:
            continue
        players = [{"name": n, "rounds": json.loads(r or "[]")} for n, r in con.execute(
            "SELECT name, rounds FROM golf_players WHERE event_id = ?", (event_id,))]
        block = (morning_block if mode == "morning" else evening_block)(event, players)
        if block:
            blocks.append(block)
    con.close()
    return blocks