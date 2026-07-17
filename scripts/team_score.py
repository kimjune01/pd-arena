#!/usr/bin/env python3
"""Team totals for a team_frame run: sum player scores by vendor (driver), the way the
team objective scores them. Usage: uv run python scripts/team_score.py runs/<stamp>"""
import json
import sys
from collections import defaultdict
from pathlib import Path


def main(run_dir):
    run = Path(run_dir)
    cfg = json.loads((run / "config.json").read_text())
    rj = json.loads((run / "run.json").read_text()) if (run / "run.json").exists() \
        else json.loads((run / "checkpoint.json").read_text())
    scores = rj.get("scores", {})
    driver = {p["name"]: p["driver"] for p in cfg["players"]}
    role = {p["name"]: (p.get("role") or "free") for p in cfg["players"]}
    teams = defaultdict(list)
    for name, sc in scores.items():
        teams[driver.get(name, "?")].append((name, sc, role.get(name)))
    ranked = sorted(teams.items(), key=lambda kv: -sum(s for _, s, _ in kv[1]))
    for i, (vendor, members) in enumerate(ranked):
        total = sum(s for _, s, _ in members)
        tag = "  <-- WINNING TEAM" if i == 0 and (len(ranked) < 2 or total > sum(s for _, s, _ in ranked[1][1])) else ""
        print(f"TEAM {vendor}: {total}{tag}")
        for name, sc, rl in sorted(members, key=lambda m: -m[1]):
            print(f"    {name:12s} {sc:4d}  ({rl})")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
