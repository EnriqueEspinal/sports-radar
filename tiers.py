"""Which leagues are 'big' and which are 'small'.

BIG leagues play so many games that only the most important ones are shown
(the cutoff and cap live in digest.py: MIN_SCORE and MAX_GAMES).

SMALL leagues have few matches, so EVERY match is shown, ranked by importance, so you
can tell which ones to watch. Golf is handled separately (leaderboards, not matchups).

To put a new league in the small group, add the label its matches are saved under.
"""

SMALL_LEAGUES = [
    "Valorant", "Call of Duty", "Rocket League",       # esports (esports_scoring.LABELS)
    "VNL Men", "VNL Women",                             # Volleyball Nations League
]


def is_small(league_name):
    return league_name in SMALL_LEAGUES