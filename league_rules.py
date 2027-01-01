"""How each league's standings work: one place to edit when a league changes its rules.

zones   (first rank, last rank, weight, name): the spots that matter and how much.
        Weight 1.0 = a full-value prize; a smaller weight = a lesser prize.
metric  "points" (soccer, NHL) or "winloss" (wins minus losses: NBA, NFL, MLB, volleyball)
unit    how far one win vs one loss moves the metric (3 for soccer points, 2 for NHL points
        and for wins-minus-losses). Gaps are measured in "games" using this.
games   regular-season games per team

Run  python league_rules.py  to print what is assumed today and when it was checked.
"""
from datetime import date, datetime

RULES = {
    "NFL": {"games": 17,  "sort": "winPercent", "metric": "winloss", "unit": 2,
            "zones": [(1, 7, 1.0, "playoff")], "noun": "playoff"},
    "NBA": {"games": 82,  "sort": "winPercent", "metric": "winloss", "unit": 2,
            "zones": [(1, 10, 1.0, "playoff")], "noun": "playoff"},      # 1-6 direct, 7-10 play-in
    "MLB": {"games": 162, "sort": "winPercent", "metric": "winloss", "unit": 2,
            "zones": [(1, 6, 1.0, "playoff")], "noun": "playoff"},
    "NHL": {"games": 82,  "sort": "points",     "metric": "points",  "unit": 2,
            "zones": [(1, 8, 1.0, "playoff")], "noun": "playoff"},
    "MLS": {"games": 34,  "sort": "points",     "metric": "points",  "unit": 3,
            "zones": [(1, 9, 1.0, "playoff")], "noun": "playoff"},
    "EPL": {"games": 38,  "sort": "points",     "metric": "points",  "unit": 3,
            "zones": [(1, 4, 1.0, "Champions League"),
                      (5, 5, 0.85, "European 5th spot"),
                      (6, 7, 0.5, "Europa/Conference"),
                      (18, 20, 1.0, "relegation")],
            "noun": "top-4 / relegation"},
    "UCL": {"games": 8,   "sort": "points",     "metric": "points",  "unit": 3,
            "zones": [(1, 8, 1.0, "top-8"), (9, 24, 0.85, "knockout-playoff")],
            "noun": "knockout"},
}

# Rule changes that start on a date: the latest one that has started wins.
OVERRIDES = {
    # MLS 2027 "sprint" season (Feb 19 - May 8): 14 games each, top 8 per conference.
    "MLS": [(date(2027, 1, 1), {"games": 14, "zones": [(1, 8, 1.0, "playoff")]})],
}

# What the settings are based on, and when they were last checked.
NOTES = {
    "EPL": ("2026-12-21", "Top 4 = Champions League. England earned a 5th Champions League place through "
            "UEFA's performance spot for 2025-26 and 2026-27; it is decided by European results each season, "
            "so 5th is treated as a probable extra. 6th-7th usually Europa/Conference (cup winners shift this). "
            "Bottom 3 relegated."),
    "MLS": ("2026-12-21", "2026 season ended Dec 18. 2027 sprint season: 14 games each, top 8 per conference. "
            "From July 2027: one 16-team table (5 division winners + 11 best) - update this file then."),
    "NFL": ("2026-12-21", "14-team format (7 per conference) confirmed unchanged for 2026."),
    "NBA": ("2026-12-21", "Top 6 per conference direct, seeds 7-10 play in (confirmed for 2026-27)."),
    "MLB": ("2026-12-21", "12-team format (6 per league). Proposed changes in labor talks are not adopted."),
    "NHL": ("not re-checked", "16 teams (8 per conference); assumed unchanged."),
    "UCL": ("not re-checked", "League phase: top 8 to the Round of 16, 9-24 to the knockout playoff; assumed unchanged."),
}


def rules_for(key, today=None):
    """The league's rules as of `today`, with any dated overrides applied."""
    rule = dict(RULES[key])
    today = today or datetime.now().date()
    for start, change in sorted(OVERRIDES.get(key, []), key=lambda item: item[0]):
        if today >= start:
            rule.update(change)
    return rule


def zones_of(rule):
    """Zones as (first, last, weight, name), filling in defaults for simple (first, last) pairs."""
    out = []
    for zone in rule.get("zones", []):
        first, last = zone[0], zone[1]
        weight = zone[2] if len(zone) > 2 else 1.0
        name = zone[3] if len(zone) > 3 else rule.get("noun", "playoff")
        out.append((first, last, weight, name))
    return out


if __name__ == "__main__":
    for key in RULES:
        rule = rules_for(key)
        checked, why = NOTES.get(key, ("?", ""))
        spots = ", ".join(f"{n} {a}-{b}" + (f" (x{w})" if w != 1.0 else "") for a, b, w, n in zones_of(rule))
        print(f"{key}: {rule['games']} games | {spots}\n    checked {checked}: {why}\n")