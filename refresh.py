"""Pull fresh games, recalculate importance scores, refresh golf."""
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent

# (script, required). A required script that fails stops the run; optional ones
# are skipped if the file isn't there and never block the rest.
STEPS = [
    ("espn_collector.py", True),
    ("vnl_collector.py", False),     # volleyball: only active during the VNL window
    ("esports_collector.py", False), # Valorant, Call of Duty, Rocket League (needs a PandaScore token)
    ("importance.py", True),         # must come after every collector
    ("golf_collector.py", False),
]

for script, required in STEPS:
    if not (HERE / script).exists():
        if required:
            print(f"{script} is missing")
            sys.exit(1)
        continue
    print(f"\n[{datetime.now():%Y-%m-%d %H:%M}] Running {script}")
    code = subprocess.run([sys.executable, script], cwd=HERE).returncode
    if code != 0:
        print(f"{script} failed with code {code}" + ("" if required else " (continuing)"))
        if required:
            sys.exit(code)

print("Refresh complete.")