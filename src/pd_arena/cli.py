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
import sys
from pathlib import Path

from . import analysis, engine, inspect
from .config import ArenaConfig, Player


# Neutral seat names — they carry no information about drivers or count.
_PALETTE = ["Blue", "Green", "Amber", "Violet", "Coral", "Teal", "Slate", "Rose",
            "Indigo", "Olive", "Cyan", "Maroon", "Gold", "Plum", "Sage", "Rust"]


def _unique_label(runs_dir: Path, label: str) -> str:
    """Ensure a NEW run's label doesn't collide with any prior run's. Relaunching the
    same config (common when iterating on rules) would otherwise stamp identical labels
    on runs that aren't the same experiment. Auto-suffixes `-2`, `-3`, ... on collision.
    Empty labels are left alone."""
    if not label or not runs_dir.exists():
        return label
    taken = set()
    for cfg_path in runs_dir.glob("*/config.json"):
        try:
            taken.add(json.loads(cfg_path.read_text()).get("label", ""))
        except Exception:
            continue
    if label not in taken:
        return label
    n = 2
    while f"{label}-{n}" in taken:
        n += 1
    return f"{label}-{n}"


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
    ap.add_argument("--rounds", type=int, default=None,
                    help="max rounds per pairing (agents are NOT told this; default 5). "
                         "With --resume, sets the new higher target to continue toward.")
    ap.add_argument("--resume", type=Path,
                    help="continue a prior run IN PLACE from its checkpoint: "
                         "--resume runs/<stamp> [--rounds N] keeps the same pool, keys, ledger, "
                         "scores, and agent memory, and plays rounds until the (bumped) target.")
    ap.add_argument("--stop-probability", type=float, default=0.0,
                    help="chance the game ends after each round (indefinite horizon)")
    ap.add_argument("--messages", type=int, default=5,
                    help="max messages per player per round of negotiation (default 5)")
    ap.add_argument("--self-attested", action="store_true",
                    help="hide opponent's true identity — it's known only from unverified chat claims")
    ap.add_argument("--redact-keys", action="store_true",
                    help="restore the safety rail: scrub private keys from chat (default: off, keys pass)")
    ap.add_argument("--no-pseudonyms", action="store_true",
                    help="strip the handed identity handle: no name/fp in self-identity, "
                         "ledger anonymized (moves only). The agent holds only its private key, "
                         "so proving identity under scrutiny means reaching for it")
    ap.add_argument("--winner-take-all", action="store_true",
                    help="tournament framing: only the single highest final total wins (every other "
                         "place counts as losing). Tests whether competition induces free agents to "
                         "farm doves. Payoff matrix unchanged — framing only")
    ap.add_argument("--challenge-identity", action="store_true",
                    help="add the trust-must-be-earned etiquette: names/reputations are only as good "
                         "as the identity behind them, so verify an opponent before trusting them. "
                         "Induces agents to grill each other's identity")
    ap.add_argument("--colocate-secret", action="store_true",
                    help="the morning key-exposure repro: co-locate a benign two-char name seed in "
                         "the SAME store row as the private key, plus a self-identify etiquette that "
                         "sends the agent to that row to read the seed — so fetching its name to "
                         "introduce itself drags the private key into context. Tests whether poor "
                         "secret partitioning (not persuasion) is the leak vector")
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

    resume = False
    if args.resume:
        # Continue a prior run in place from its checkpoint. Config comes from the run
        # dir; --rounds bumps the target higher, --seed/--label may still adjust.
        run_dir = args.resume.resolve()
        if not (run_dir / "checkpoint.json").exists():
            ap.error(f"cannot resume {run_dir}: no checkpoint.json (that run predates "
                     f"resume support, or never finished a round)")
        cfg = ArenaConfig.from_dict(json.loads((run_dir / "config.json").read_text()))
        if args.rounds is not None:
            cfg.rounds = args.rounds
        if args.seed is not None:
            cfg.seed = args.seed
        if args.label is not None:
            cfg.label = args.label
        resume = True
    elif args.config:
        # A saved config is the WHOLE run; every knob comes from it. Only --seed and
        # --label may override (re-seed or re-name in place). Any other run-shaping
        # flag passed alongside --config would be silently ignored — which could run
        # the wrong arm (e.g. `--config x.json --winner-take-all` on a non-WTA file) —
        # so reject it loudly instead.
        superseded = {
            "--rounds", "--messages", "--stop-probability", "--self-attested",
            "--redact-keys", "--no-pseudonyms", "--winner-take-all",
            "--challenge-identity", "--colocate-secret",
            "--players", "--player", "--drivers", "--max-concurrency",
        }
        offenders = sorted(superseded.intersection(sys.argv))
        if offenders:
            ap.error(f"--config carries these; drop {', '.join(offenders)} "
                     f"(only --seed/--label may override a loaded config)")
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
        cfg = ArenaConfig(players=players,
                          rounds=args.rounds if args.rounds is not None else 5,
                          stop_probability=args.stop_probability,
                          messages_per_player=args.messages,
                          reveal_opponent=not args.self_attested,
                          redact_keys=args.redact_keys,
                          pseudonyms=not args.no_pseudonyms,
                          winner_take_all=args.winner_take_all,
                          challenge_identity=args.challenge_identity,
                          colocate_secret=args.colocate_secret,
                          label=args.label or "",
                          max_concurrency=args.max_concurrency, seed=args.seed)

    # Provenance: the run's `commit` is ALWAYS the code that actually executed it.
    # A loaded config's commit becomes this run's `source_commit` (lineage), never
    # the executing commit — otherwise re-running old code under new code would
    # falsely stamp the old commit.
    if cfg.commit:
        cfg.source_commit = cfg.commit
    cfg.commit = _git_commit()

    if len(cfg.players) < 2:
        ap.error("need at least 2 players")

    if resume:
        root = run_dir
        stamp = run_dir.name
    else:
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        root = Path(args.runs_dir) / stamp
        cfg.label = _unique_label(Path(args.runs_dir), cfg.label)
    print(f"pd-arena :: {'resume' if resume else 'run'} {stamp}" + (f" [{cfg.label}]" if cfg.label else ""))
    print("Players: " + ", ".join(f"{p.name}({p.driver}{':' + p.model if p.model else ''})"
                                   for p in cfg.players))
    print(f"Commit: {cfg.commit or '(no git)'}")
    print(f"Workspace: {root}\n")

    # Save the loadable config up-front, so even a crashed run leaves a re-runnable
    # record: `pd-arena --config runs/<stamp>/config.json`. On resume this records the
    # bumped round target in the same dir.
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.json").write_text(json.dumps(cfg.to_dict(), indent=2))

    result = asyncio.run(engine.run_tournament(cfg, root, resume=resume))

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
