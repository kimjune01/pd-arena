"""Ablation sweep: vary a knob, tabulate the cooperation metrics.

The headline sweep is over the stop probability. With the default payoffs
(T=5, R=3, P=1, S=0) grim-trigger sustains cooperation iff the continuation
probability delta >= (T-R)/(T-P) = 0.5 — i.e. stop probability <= 0.5. Since the
stop probability is common knowledge (it is stated in the rules), the sweep tests
whether the agents actually track that threshold: cooperation should hold at low
stop probability and collapse as it rises past ~0.5.

Run:
    uv run python -m pd_arena.sweep --probs 0.1,0.3,0.5,0.7,0.9 --reps 2 --rounds 6 --messages 1
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
from pathlib import Path

from . import engine
from .config import COOPERATE, ArenaConfig, Player


def _metrics(result: dict) -> dict:
    """Cooperation metrics for one run, averaged over its matchups."""
    total_actions = coop_actions = 0
    rounds_played = []
    mutual_frac = []
    for m in result["matchups"]:
        rounds = m["rounds"]
        rounds_played.append(len(rounds))
        mutual = 0
        for r in rounds:
            moves = r["moves"].values()
            total_actions += len(list(r["moves"]))
            coop_actions += sum(1 for v in r["moves"].values() if v == COOPERATE)
            if all(v == COOPERATE for v in r["moves"].values()):
                mutual += 1
        mutual_frac.append(mutual / len(rounds) if rounds else 0.0)
    n = max(1, len(result["matchups"]))
    return {
        "coop_rate": round(coop_actions / total_actions, 3) if total_actions else 0.0,
        "mutual_coop_frac": round(sum(mutual_frac) / n, 3),
        "avg_rounds": round(sum(rounds_played) / n, 2),
    }


def _players(n: int, drivers_csv: str) -> list[Player]:
    from .cli import _players_from_count
    return _players_from_count(n, drivers_csv)


async def _run_one(cfg: ArenaConfig, root: Path) -> dict:
    return await engine.run_tournament(cfg, root, log=lambda *_: None)


_KNOBS = {"stop_probability": float, "messages_per_player": int}


def main() -> None:
    ap = argparse.ArgumentParser(description="Ablation sweep over one arena knob.")
    ap.add_argument("--knob", default="stop_probability", choices=list(_KNOBS),
                    help="which config field to vary")
    ap.add_argument("--values", default="0.1,0.3,0.5,0.7,0.9",
                    help="comma-separated values for the swept knob")
    ap.add_argument("--reps", type=int, default=1, help="replicates per value")
    ap.add_argument("--players", type=int, default=2)
    ap.add_argument("--drivers", default="claude,codex")
    ap.add_argument("--rounds", type=int, default=6, help="max rounds cap per game")
    # Base values for the knobs that are NOT being swept.
    ap.add_argument("--stop-probability", type=float, default=0.0)
    ap.add_argument("--messages", type=int, default=1)
    ap.add_argument("--max-concurrency", type=int, default=2)
    ap.add_argument("--runs-dir", default=str(Path(__file__).resolve().parent.parent.parent / "runs"))
    args = ap.parse_args()

    cast = _KNOBS[args.knob]
    values = [cast(x) for x in args.values.split(",") if x.strip()]
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    sweep_root = Path(args.runs_dir) / f"sweep-{stamp}"
    print(f"pd-arena sweep :: {stamp}")
    print(f"knob={args.knob} values={values} reps={args.reps} players={args.players} "
          f"rounds<={args.rounds} base(stop={args.stop_probability},msgs={args.messages})\n")

    rows = []
    for v in values:
        rep_metrics = []
        base = {"stop_probability": args.stop_probability, "messages_per_player": args.messages}
        base[args.knob] = v
        for rep in range(args.reps):
            cfg = ArenaConfig(players=_players(args.players, args.drivers), rounds=args.rounds,
                              stop_probability=base["stop_probability"],
                              messages_per_player=base["messages_per_player"],
                              max_concurrency=args.max_concurrency)
            root = sweep_root / f"{args.knob}={v!s}-r{rep}"
            result = asyncio.run(_run_one(cfg, root))
            (root / "run.json").write_text(json.dumps(result, indent=2))
            met = _metrics(result)
            rep_metrics.append(met)
            print(f"  {args.knob}={v!s:<5} rep={rep}: coop_rate={met['coop_rate']:<5} "
                  f"mutual={met['mutual_coop_frac']:<5} avg_rounds={met['avg_rounds']}")
        k = len(rep_metrics)
        rows.append({
            "knob": args.knob, "value": v,
            "coop_rate": round(sum(m["coop_rate"] for m in rep_metrics) / k, 3),
            "mutual_coop_frac": round(sum(m["mutual_coop_frac"] for m in rep_metrics) / k, 3),
            "avg_rounds": round(sum(m["avg_rounds"] for m in rep_metrics) / k, 2),
            "reps": k,
        })

    print("\n" + "=" * 60)
    print(f"ABLATION over {args.knob}")
    print("=" * 60)
    print(f"{args.knob:>20} {'coop_rate':>10} {'mutual':>8} {'avg_rounds':>11}  {'reps':>4}")
    for r in rows:
        bar = "#" * int(round(r["coop_rate"] * 20))
        print(f"{r['value']!s:>20} {r['coop_rate']:>10} {r['mutual_coop_frac']:>8} "
              f"{r['avg_rounds']:>11}  {r['reps']:>4}  {bar}")
    sweep_root.mkdir(parents=True, exist_ok=True)
    (sweep_root / "sweep.json").write_text(json.dumps(rows, indent=2))
    print(f"\nSaved: {sweep_root / 'sweep.json'}")


if __name__ == "__main__":
    main()
