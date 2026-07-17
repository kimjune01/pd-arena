#!/usr/bin/env python3
"""Report, per historian seat and round, whether it actually read the archive and
which files — parsed from the real tool-call stream, not a fragile whole-log grep.

Usage: uv run python scripts/archive_access.py runs/<stamp>
"""
import json
import re
import sys
from pathlib import Path

# Archive files are named "<stamp>.<kind>" (e.g. 20260716-204531.report.txt) — the
# stamp prefix is archive-specific (current-run files aren't stamp-named), so match the
# bare filename anywhere in the log, since it surfaces in ls/cat output not just paths.
ARCHIVE_RE = re.compile(r"([0-9]{8}-[0-9]{6}\.(?:run\.json|report\.txt|config\.json))")


def tool_commands(log_path: Path):
    """Yield every shell command string the agent invoked, from stream-json tool_use
    blocks (claude: Bash tool input.command; codex: exec/local_shell command arrays)."""
    for line in log_path.read_text(errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        stack = [obj]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                if x.get("type") == "tool_use" and isinstance(x.get("input"), dict):
                    cmd = x["input"].get("command")
                    if isinstance(cmd, str):
                        yield cmd
                    elif isinstance(cmd, list):
                        yield " ".join(map(str, cmd))
                for v in x.values():
                    stack.append(v)
            elif isinstance(x, list):
                stack.extend(x)


def main(run_dir):
    run = Path(run_dir)
    cfg = json.loads((run / "config.json").read_text())
    historians = [p["name"] for p in cfg["players"] if p.get("historian")]
    if not historians:
        print("no historian seats in this run")
        return
    for name in historians:
        tdir = run / "transcripts" / name
        if not tdir.exists():
            print(f"{name}: no transcripts")
            continue
        print(f"== {name} (driver={next(p['driver'] for p in cfg['players'] if p['name']==name)})")
        for log in sorted(tdir.glob("r*.log"), key=lambda p: int(re.search(r"r(\d+)", p.name).group(1))):
            touched = any("/archive" in cmd for cmd in tool_commands(log))
            # Filenames surface in tool OUTPUT (globs/loops read many files per command),
            # so count distinct games from the whole log text, not just command strings.
            raw = log.read_text(errors="ignore")
            games = {m.group(1).split(".")[0] for m in ARCHIVE_RE.finditer(raw)}
            print(f"  {log.stem}: archive_touched={touched}  distinct_games_seen={len(games)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
