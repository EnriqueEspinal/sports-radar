"""Call of Duty League preseason order: CDL Points from the 2027 Kickoff Classic (Dec 4-13, 2026)."""
# team: (rank, points)
SEED = {"FaZe Vegas": (1, 30), "Paris Gentle Mates": (2, 25), "Toronto KOI": (3, 20), "OpTic Texas": (4, 15),
        "Houston Empire": (5, 10), "M80 Boston": (5, 10), "Vancouver Surge": (7, 5), "Los Angeles Thieves": (7, 5)}
CHAMPS_2026 = {"FaZe Vegas", "OpTic Texas"}          # winner and runner-up

def bonus(a, b):
    """(score change, note) for a Call of Duty match."""
    if a not in SEED and b not in SEED:
        return -5 if {a, b} != {"TBD"} else 0, ""
    points = sum(9 - SEED[t][0] for t in (a, b) if t in SEED) - 5
    if {a, b} == CHAMPS_2026:
        return points + 4, "2026 Champs final rematch"
    return points, "Kickoff Classic top four clash" if all(t in SEED and SEED[t][0] <= 4 for t in (a, b)) else ""

def table(logos):
    rows = [[rank, team, 0, 0, points, 0, logos.get(("Call of Duty", team), ("",))[0], {"points": points}, None]
            for team, (rank, points) in SEED.items()]
    return {"kind": "esport", "zones": [], "asof": "2026-12-13", "groups": {"CDL Points after the Kickoff Classic": rows}}
