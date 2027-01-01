"""Is this game a playoff game, and which round? Used by importance.py.

detect(league_key, stage_text) returns None for regular-season games, or a dict:
    label    e.g. "AFC Wild Card Round", "East First Round", "CFP Quarterfinal"
    kind     "fixed"  -> the round decides the importance (value)
             "scaled" -> value is a base; importance also rises with team quality
    value    importance (fixed) or base (scaled)
    context  e.g. "Game 5 · series tied 2-2" (when ESPN supplies series info)
    bump     small extra for clinch / win-or-go-home games
"""
import re

POST_TOKEN = re.compile(r"post[- ]?season|playoff")

# (regex, label, kind, value, needs_postseason_marker, add_conference_prefix)
# Order matters: most specific first. "needs_postseason_marker" is for round names
# that also appear in regular-season tournaments (e.g. a November "First Round").
ROUNDS = {
    "NFL": [
        (r"pro bowl",                                   "Pro Bowl",                "fixed", 30,  False, False),
        (r"super bowl",                                 "Super Bowl", "fixed", 100, False, False),
        (r"conference championship|afc championship|nfc championship",
                                                        "Conference Championship", "fixed", 98,  False, True),
        (r"divisional",                                 "Divisional Round", "fixed", 94,  False, True),
        (r"wild[- ]?card",                              "Wild Card Round", "fixed", 90,  False, True),
    ],
    "NBA": [
        (r"nba finals",                                 "NBA Finals", "fixed", 100, False, False),
        (r"conference finals|east finals|west finals|(eastern|western).*finals",
                                                        "Conference Finals", "fixed", 96,  False, True),
        (r"semifinals",                                 "Conference Semifinals", "fixed", 92,  False, True),
        (r"1st round|first round",                      "First Round", "fixed", 88,  False, True),
        (r"play[- ]?in",                                "Play-In Tournament", "fixed", 84,  False, True),
    ],
    "NHL": [
        (r"stanley cup final",                          "Stanley Cup Final", "fixed", 100, False, False),
        (r"conference final",                           "Conference Final", "fixed", 96,  False, True),
        (r"2nd round|second round",                     "Second Round", "fixed", 92,  False, True),
        (r"1st round|first round",                      "First Round", "fixed", 88,  False, True),
    ],
    "MLB": [
        (r"world series",                               "World Series", "fixed", 100, False, False),
        (r"championship series|alcs|nlcs",              "League Championship Series", "fixed", 97, False, False),
        (r"division series|alds|nlds",                  "Division Series", "fixed", 93,  False, False),
        (r"wild[- ]?card",                              "Wild Card Series", "fixed", 90,  False, False),
    ],
    "MLS": [
        (r"mls cup",                                    "MLS Cup", "fixed", 98,  False, False),
        (r"conference final",                           "Conference Final", "fixed", 92,  False, True),
        (r"conference semifinal",                       "Conference Semifinal", "fixed", 86,  False, True),
        (r"round one|first round|wild[- ]?card",       "Round One", "fixed", 82,  False, False),
    ],
    "NCAAF": [
        (r"national championship",                      "CFP National Championship", "fixed", 100, False, False),
        (r"semifinal",                                  "CFP Semifinal", "fixed", 98,  False, False),
        (r"quarterfinal",                               "CFP Quarterfinal", "fixed", 95,  False, False),
        (r"1st round|first round",                      "CFP First Round", "fixed", 92,  True,  False),
        (r"conference championship|conf\.? championship|\b(sec|big ten|big 12|acc|sun belt|mountain west|american|mac|conference usa|c-usa) championship",
                                                        "Conference championship game", "scaled", 50, False, False),
        (r"\bbowl\b",                                   "Bowl game", "scaled", 40,  False, False),
    ],
    "NCAAB": [
        (r"national championship",                      "National Championship", "fixed", 100, False, False),
        (r"final four",                                 "Final Four", "fixed", 98,  False, False),
        (r"elite (8|eight)",                            "Elite Eight", "fixed", 95,  False, False),
        (r"sweet (16|sixteen)",                         "Sweet 16", "fixed", 92,  False, False),
        (r"2nd round|second round",                     "Second Round", "fixed", 88,  True,  False),
        (r"first four",                                 "First Four", "fixed", 70,  False, False),
        (r"1st round|first round",                      "First Round", "fixed", 86,  True,  False),
    ],
    "UCL": [
        (r"semifinal|semi-final",                       "Semifinal", "fixed", 96,  False, False),
        (r"quarterfinal|quarter-final",                 "Quarterfinal", "fixed", 92,  False, False),
        (r"round of 16|last 16",                        "Round of 16", "fixed", 88,  False, False),
        (r"play-?off",                                  "Knockout Round Playoff", "fixed", 82,  False, False),
        (r"\bfinal\b",                                  "Final", "fixed", 100, False, False),
    ],
}

# Postseason marker present but no round name recognized: still say it's a playoff game.
FALLBACK = {
    "NFL":   ("Playoffs",              "fixed",  92),
    "NBA":   ("Playoffs",              "fixed",  88),
    "NHL":   ("Playoffs",              "fixed",  88),
    "MLB":   ("Postseason",            "fixed",  90),
    "MLS":   ("Playoffs",              "fixed",  82),
    "NCAAF": ("Postseason game",       "scaled", 40),
    "NCAAB": ("Postseason tournament", "scaled", 55),
}

# A regular-season game can never outscore the earliest playoff round of its league
# (just under it), however strong the matchup looks on the standings.
REGULAR_CAP = {
    "NFL": 89, "NBA": 83, "NHL": 87, "MLB": 89, "MLS": 81,
    "UCL": 81, "NCAAF": 91, "NCAAB": 85,
}


def cap(key, score):
    return min(score, REGULAR_CAP.get(key, 100))


# league -> (pattern, how to show the match, spell out the word "Conference"?)
CONFERENCE = {
    "NFL": (r"\b(afc|nfc)\b", str.upper, False),
    "NBA": (r"\b(east|west)(?:ern)?\b", lambda s: s.capitalize(), False),
    "NHL": (r"\b(east|west)ern\b", lambda s: s.capitalize() + "ern", True),
    "MLS": (r"\b(east|west)ern\b", lambda s: s.capitalize() + "ern", True),
}


def _clean(text):
    return re.sub(r"\s+", " ", (text or "").lower().replace("\u2019", "'")).strip()


def series_info(text):
    """Pull 'Game 5', 'series tied 2-2', and clinch/elimination hints out of ESPN's text."""
    parts = [p.strip() for p in (text or "").split("|")]
    summary = next((p for p in parts
                    if re.search(r"series|tied", p, re.I) and re.search(r"\d\s*-\s*\d", p)), None)
    total_match = re.search(r"best of (\d+)", text or "", re.I)
    total = int(total_match.group(1)) if total_match else None
    game_match = re.search(r"\bgame (\d+)\b", text or "", re.I)

    wins = None
    if summary:
        m = re.search(r"(\d+)\s*-\s*(\d+)", summary)
        wins = (int(m.group(1)), int(m.group(2)))
        if re.search(r"\bwins?\b", summary, re.I):          # series already decided
            return {"context": "", "bump": 0}

    bits, bump = [], 0
    if game_match:
        bits.append(f"Game {game_match.group(1)}")
    elif wins:
        bits.append(f"Game {sum(wins) + 1}")
    if summary:
        bits.append(summary[0].lower() + summary[1:] if summary.startswith("Series") else summary)
    if wins and total:
        needed = total // 2 + 1
        if wins[0] == wins[1] == needed - 1:
            bits.append("winner takes all")
            bump = 6
        elif max(wins) == needed - 1:
            bits.append("a win can clinch")
            bump = 3
    return {"context": " \u00B7 ".join(bits), "bump": bump}


def detect(key, text):
    t = _clean(text)
    if not t or key not in ROUNDS:
        return None
    if key == "NBA" and re.search(r"nba cup|emirates", t):
        return None                       # NBA Cup games are regular-season games
    has_post = bool(POST_TOKEN.search(t))

    match = None
    for pattern, label, kind, value, needs_post, conf in ROUNDS[key]:
        if re.search(pattern, t) and (has_post or not needs_post):
            match = (label, kind, value, conf)
            break
    if match is None and has_post and key in FALLBACK:
        label, kind, value = FALLBACK[key]
        match = (label, kind, value, False)
    if match is None:
        return None

    label, kind, value, conf = match
    if conf and key in CONFERENCE:
        pattern, name, spell_out = CONFERENCE[key]
        m = re.search(pattern, t)
        if m:
            prefix = name(m.group(1))
            if label == "Conference Championship":          # "AFC Championship"
                label = f"{prefix} Championship"
            elif spell_out and "Conference" not in label:   # "Eastern Conference First Round"
                label = f"{prefix} Conference {label}"
            else:
                label = f"{prefix} {label}"
    info = series_info(text) if kind == "fixed" else {"context": "", "bump": 0}
    return {"label": label, "kind": kind, "value": value, **info}
