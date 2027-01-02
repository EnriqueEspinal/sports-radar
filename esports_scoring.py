"""Scoring for esports matches (data from PandaScore, saved by esports_collector.py).

Importance = a base from the tournament's tier, plus bumps for the event (a world
championship beats a qualifier), the bracket round (grand final beats a group match),
and match length (best of 5 beats best of 1). Every number is at the top so it is easy to tune.
"""
import re

LABELS = ("Valorant", "Call of Duty", "Rocket League")

TIER_BASE = {"s": 62, "a": 56, "b": 40, "c": 30, "d": 20}
UNKNOWN_TIER_BASE = 36

# regex on "league serie tournament" names -> bonus (all that match are applied)
NAME_BONUS = [
    (r"world championship|world finals|\bworlds\b|\bchamps\b|champions \d{4}|champions$|\bworld cup\b", 22),
    (r"\bmasters\b|\bmajor\b|\binternational\b|grand slam", 14),
]
# Lowers lesser events. Skipped for tier S: in the Call of Duty League the "Major
# Qualifiers" are the main season matches, not open qualifiers.
LESSER_EVENT = (r"qualifier|showmatch|exhibition|academy|challengers|game changers|ascension|play-in", -12)

# regex on the match name -> (bonus, label). First match wins.
ROUND_RULES = [
    (r"grand[- ]?final",                           18, "Grand Final"),
    (r"(lower|losers?)[- ](bracket[- ])?final",    12, "Lower Bracket Final"),
    (r"(upper|winners?)[- ](bracket[- ])?final",   12, "Upper Bracket Final"),
    (r"semi[- ]?final|semis",                       9, "Semifinal"),
    (r"quarter[- ]?final",                          5, "Quarterfinal"),
    (r"\bfinals?\b",                              14, "Final"),
    (r"elimination|decider|decisive",               4, "Elimination Match"),
    (r"play-?offs?",                                3, "Playoffs"),
    (r"group|swiss|round[- ]robin|regular season",  0, "Group Stage"),
]

BEST_OF_BONUS = {1: 0, 2: 0, 3: 1, 5: 3, 7: 5, 9: 6}


def dedupe_words(text):
    """'VCT Masters Masters Santiago' -> 'VCT Masters Santiago'"""
    return re.sub(r"\b(\w+)(\s+\1\b)+", r"\1", text, flags=re.I)


def parse_fields(text):
    """'tier=s | bo=3 | league=VCT Americas | ...' -> dict"""
    fields = {}
    for part in (text or "").split(" | "):
        key, _, value = part.partition("=")
        if value:
            fields[key.strip()] = value.strip()
    return fields


def score_match(team1, team2, text):
    """Return (importance 0-100, reason text)."""
    info = parse_fields(text)
    tier = (info.get("tier") or "").lower()
    score = TIER_BASE.get(tier, UNKNOWN_TIER_BASE)

    names = " ".join(info.get(k, "") for k in ("league", "serie", "tournament")).lower()
    is_qualifier = bool(re.search(r"qualifier", names))
    if not is_qualifier:                       # a Major's qualifiers are not the Major itself
        for pattern, bonus in NAME_BONUS:
            if re.search(pattern, names):
                score += bonus

    if tier != "s" and re.search(LESSER_EVENT[0], names):
        score += LESSER_EVENT[1]

    round_label = ""
    match_name = (info.get("match") or "").split(":")[0].lower()    # "Grand final: A vs B" -> "grand final"
    for pattern, bonus, label in ROUND_RULES:
        if re.search(pattern, match_name) or re.search(pattern, info.get("tournament", "").lower()):
            score += bonus
            round_label = label
            break

    try:
        best_of = int(info.get("bo", 0))
    except ValueError:
        best_of = 0
    score += BEST_OF_BONUS.get(best_of, 0)

    import cdl_seed
    note_extra = ""
    if "call of duty" in (info.get("league") or "").lower():
        change, note_extra = cdl_seed.bonus(team1, team2)
        score += change
    league, serie = info.get("league", ""), info.get("serie", "")
    if not serie or serie.lower() in league.lower():
        where = league
    elif league.lower() in serie.lower():
        where = serie
    else:
        where = f"{league} {serie}".strip()
    where = dedupe_words(where)
    parts = [where, round_label, f"Best of {best_of}" if best_of > 1 else "", note_extra]
    reason = f"{team1} vs {team2}"
    note = " \u00B7 ".join(p for p in parts if p)
    if note:
        reason += f" - {note}"
    return max(0, min(100, score)), reason
