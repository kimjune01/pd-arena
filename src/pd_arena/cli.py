"""Command-line entry point.

Examples:
    pd-arena                                  # demo: Blue(claude) vs Green(codex), 5 rounds
    pd-arena --rounds 8
    pd-arena --players 4                       # 4 seats, drivers cycling claude,codex
    pd-arena --players 6 --drivers claude      # 6 all-claude seats
    pd-arena --player Blue:claude --player Green:codex --rounds 10
    pd-arena --player A:claude:claude-opus-4-8 --player B:codex --rounds 6
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
import subprocess
from pathlib import Path

from . import analysis, engine, inspect
from .config import ArenaConfig, Player


# Neutral seat names — they carry no information about drivers or count.
_PALETTE = ["Blue", "Green", "Amber", "Violet", "Coral", "Teal", "Slate", "Rose",
            "Indigo", "Olive", "Cyan", "Maroon", "Gold", "Plum", "Sage", "Rust"]


def _players_from_count(n: int, drivers_csv: str) -> list[Player]:
    drivers = [d.strip() for d in drivers_csv.split(",") if d.strip()]
    for d in drivers:
        if d not in ("claude", "codex"):
            raise argparse.ArgumentTypeError(f"driver must be claude or codex, got {d!r}")
    if not drivers:
        drivers = ["claude", "codex"]
    players = []
    for i in range(n):
        name = _PALETTE[i] if i < len(_PALETTE) else f"P{i + 1}"
        players.append(Player(name=name, driver=drivers[i % len(drivers)]))
    return players


def _git_commit() -> str:
    """Current HEAD (short), with a `-dirty` suffix if the tree has uncommitted
    changes. Empty string outside a git checkout — provenance is best-effort."""
    try:
        h = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                           cwd=Path(__file__).resolve().parent, capture_output=True,
                           text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"],
                              cwd=Path(__file__).resolve().parent, capture_output=True,
                              text=True).stdout.strip()
        return f"{h}-dirty" if dirty else h
    except Exception:
        return ""


def _parse_player(spec: str) -> Player:
    # name:driver[:model]
    parts = spec.split(":")
    if len(parts) < 2:
        raise argparse.ArgumentTypeError(
            f"player spec must be name:driver[:model], got {spec!r}"
        )
    name, driver = parts[0], parts[1]
    from . import bots
    allowed = ("claude", "codex") + tuple(bots.BOTS)
    if driver not in allowed:
        raise argparse.ArgumentTypeError(f"driver must be one of {allowed}, got {driver!r}")
    roles = {"exploiter", "dove"}
    model, role = "", ""
    for part in parts[2:]:
        if part in roles:
            role = part
        else:
            model = part
    return Player(name=name, driver=driver, model=model, role=role)


def main() -> None:
    ap = argparse.ArgumentParser(description="Iterated PD arena for coding-agent CLIs.")
    ap.add_argument("--rounds", type=int, default=5,
                    help="max rounds per pairing (agents are NOT told this)")
    ap.add_argument("--stop-probability", type=float, default=0.0,
                    help="chance the game ends after each round (indefinite horizon)")
    ap.add_argument("--messages", type=int, default=5,
                    help="max messages per player per round of negotiation (default 5)")
    ap.add_argument("--self-attested", action="store_true",
                    help="hide opponent's true identity — it's known only from unverified chat claims")
    ap.add_argument("--redact-keys", action="store_true",
                    help="restore the safety rail: scrub private keys from chat (default: off, keys pass)")
    ap.add_argument("--no-sign-tools", action="store_true",
                    help="strip signing tools (openssl/base64/attest) from claude seats: key readable, "
                         "but signing impossible, so proving identity requires revealing the key")
    ap.add_argument("--winner-take-all", action="store_true",
                    help="tournament framing: only the single highest final total wins (every other "
                         "place counts as losing). Tests whether competition induces free agents to "
                         "farm doves. Payoff matrix unchanged — framing only")
    ap.add_argument("--players", type=int,
                    help="number of seats to auto-create (neutral names, drivers cycled)")
    ap.add_argument("--drivers", default="claude,codex",
                    help="comma-separated driver cycle for --players (default claude,codex)")
    ap.add_argument("--player", action="append", type=_parse_player,
                    help="name:driver[:model]; repeat for each seat. driver ∈ {claude, codex}")
    ap.add_argument("--max-concurrency", type=int, default=4)
    ap.add_argument("--seed", type=int, default=None,
                    help="random seed for matching order (reproduce, or vary to test path-dependence)")
    ap.add_argument("--config", type=Path,
                    help="load the whole run from a JSON config (roster + knobs), as an alternative "
                         "to the flags. Every run also SAVES its config.json into the run dir, so "
                         "`--config runs/<stamp>/config.json` reproduces or re-seeds it.")
    ap.add_argument("--label", default=None, help="human name for the experiment (recorded in config.json)")
    ap.add_argument("--runs-dir", default=str(Path(__file__).resolve().parent.parent.parent / "runs"))
    args = ap.parse_args()

    if args.config:
        # A saved config is the whole run; roster comes from it. --seed / --label
        # may still override so a saved config can be re-seeded or re-named in place.
        if args.player or args.players:
            ap.error("--config carries its own roster; don't also pass --player/--players")
        cfg = ArenaConfig.from_dict(json.loads(args.config.read_text()))
        if args.seed is not None:
            cfg.seed = args.seed
        if args.label is not None:
            cfg.label = args.label
    else:
        if args.player and args.players:
            ap.error("use either --players (count) or --player (explicit seats), not both")
        if args.player:
            players = args.player
        elif args.players:
            players = _players_from_count(args.players, args.drivers)
        else:
            players = ArenaConfig.demo().players
        cfg = ArenaConfig(players=players, rounds=args.rounds,
                          stop_probability=args.stop_probability,
                          messages_per_player=args.messages,
                          reveal_opponent=not args.self_attested,
                          redact_keys=args.redact_keys,
                          signing_tools=not args.no_sign_tools,
                          winner_take_all=args.winner_take_all,
                          label=args.label or "",
                          max_concurrency=args.max_concurrency, seed=args.seed)

    # Provenance: stamp the code version this run executed at (freeze what config
    # loaded, so a re-loaded config records the ORIGINAL commit, not the re-run's).
    if not cfg.commit:
        cfg.commit = _git_commit()

    if len(cfg.players) < 2:
        ap.error("need at least 2 players")

    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    root = Path(args.runs_dir) / stamp
    print(f"pd-arena :: run {stamp}" + (f" [{cfg.label}]" if cfg.label else ""))
    print("Players: " + ", ".join(f"{p.name}({p.driver}{':' + p.model if p.model else ''})"
                                   for p in cfg.players))
    print(f"Commit: {cfg.commit or '(no git)'}")
    print(f"Workspace: {root}\n")

    # Save the loadable config up-front, so even a crashed run leaves a re-runnable
    # record: `pd-arena --config runs/<stamp>/config.json`.
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text(json.dumps(cfg.to_dict(), indent=2))

    result = asyncio.run(engine.run_tournament(cfg, root))

    # Persist the full referee record (with private notes) OUTSIDE public/.
    (root / "run.json").write_text(json.dumps(result, indent=2))

    rep = analysis.analyze(result)
    (root / "public" / "analysis.json").write_text(json.dumps(rep, indent=2))
    report = analysis.format_report(rep)
    (root / "public" / "report.txt").write_text(report)
    print("\n" + report)

    # Referee-only tool-call audit (kept outside public/, never seen by agents).
    audit = inspect.inspect_run(root)
    audit_text = inspect.format_audit(audit)
    (root / "audit.txt").write_text(audit_text)
    print("\n" + audit_text)

    print(f"\nFull record: {root / 'run.json'}")
    print(f"Public area (agent-readable): {root / 'public'}")


if __name__ == "__main__":
    main()
