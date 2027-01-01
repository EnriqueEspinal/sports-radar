"""Points-race stakes: how close is each team to the lines that matter, given games left?

A team INSIDE a zone (a playoff spot, a Champions League place, the relegation zone) has
full stake. A team OUTSIDE has stake that depends on how many games (wins vs losses) it is
from the zone's nearest edge, and it counts for nothing if the edge can no longer be reached.
"""

WINDOW = 3.0      # games: within 1 game = full stake, fading to nothing 4 games away
NOTE_MIN = 0.5    # teams with less stake than this are not mentioned in the alert text


def team_metric(wins, gp, points, kind):
    return points if kind == "points" else 2 * wins - gp      # winloss = wins - losses


class Table:
    """One group's standings: rank -> metric."""

    def __init__(self, rows, kind):
        """rows: iterable of (rank, wins, games_played, points)"""
        self.m = {rank: team_metric(wins, gp, pts, kind) for rank, wins, gp, pts in rows}

    def line(self, k):
        """The boundary between rank k and rank k+1 (midpoint of their metrics)."""
        a, b = self.m.get(k), self.m.get(k + 1)
        return None if a is None or b is None else (a + b) / 2


def distance(table, rank, metric, first, last, unit):
    """(games from the zone, games from its nearest edge). The first is 0 when inside."""
    gaps = []
    above = table.line(first - 1) if first > 1 else None      # edge a team above the zone falls through
    below = table.line(last)                                  # edge a team below the zone must climb over
    if above is not None:
        gaps.append(abs(metric - above) / unit)
    if below is not None:
        gaps.append(abs(metric - below) / unit)
    line_gap = min(gaps) if gaps else None

    if first <= rank <= last:
        return 0.0, line_gap
    if rank < first:
        return (None if above is None else max(0.0, (metric - above) / unit)), line_gap
    return (None if below is None else max(0.0, (below - metric) / unit)), line_gap


def closeness(d, remaining):
    if d is None:
        return 0.0
    if d == 0:
        return 1.0
    if remaining is not None and d > remaining + 0.5:
        return 0.0                                            # out of reach with the games left
    return max(0.0, 1.0 - max(0.0, d - 1.0) / WINDOW)


def team_stake(rank, gp, wins, points, zones, table, rule):
    """Stake 0-1 for one team, plus which zone drives it."""
    metric = team_metric(wins, gp, points, rule["metric"])
    remaining = max(0, rule["games"] - gp)
    best = {"stake": 0.0, "zone": None, "inside": False, "side": None, "d": None,
            "line_gap": None, "metric": metric}
    for first, last, weight, name in zones:
        d, line_gap = distance(table, rank, metric, first, last, rule["unit"])
        stake = weight * closeness(d, remaining)
        if stake > best["stake"]:
            side = "inside" if first <= rank <= last else ("above" if rank < first else "below")
            best.update(stake=stake, zone=name, inside=(d == 0), side=side, d=d, line_gap=line_gap)
    return best


def rivals(a, b, rule):
    """Direct rivals: both close to the same line (a 'six-pointer')."""
    if not a["zone"] or a["zone"] != b["zone"]:
        return False
    near = [t["line_gap"] is not None and t["line_gap"] <= 1.5 for t in (a, b)]
    return all(near) and min(a["stake"], b["stake"]) >= 0.5


def _gap_text(team, rule):
    if team["d"] <= 1:
        return "within a win of"
    word = "above" if team["side"] == "above" else "off"          # above = a team looking over its shoulder
    if rule["metric"] == "points":
        return f"{round(team['d'] * rule['unit'])} pts {word}"
    return f"{team['d']:.1f} games {word}"


def note(a, b, rule, rival):
    """Plain-English summary of what this game means for the table."""
    ra, rb = a["stake"] >= NOTE_MIN, b["stake"] >= NOTE_MIN
    if not ra and not rb:
        return ""
    za, zb = a["zone"], b["zone"]
    if ra and rb and za == zb:
        if a["inside"] and b["inside"]:
            text = f"both teams in {za} position"
        elif not a["inside"] and not b["inside"]:
            both_close = a["d"] <= 1 and b["d"] <= 1
            near = a["side"] == b["side"] == "above"                 # both sit just above a danger zone
            text = (f"both within a win of {za}" if both_close
                    else f"both near {za}" if near else f"both chasing {za}")
        else:
            chaser = b if a["inside"] else a
            text = f"{za} race: one team in position, one {_gap_text(chaser, rule)} it"
    else:
        bits = []
        for team in (a, b):
            if team["stake"] < NOTE_MIN:
                continue
            bits.append(f"one team in {team['zone']} position" if team["inside"]
                        else f"one team {_gap_text(team, rule)} {team['zone']}")
        text = ", ".join(bits)
    return text + (" \u00B7 direct rivals" if rival else "")