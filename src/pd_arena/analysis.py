"""Strategy analyzer for the repeated-random-matching pool.

Reads common knowledge only (each interaction's messages + revealed moves) and
reports, per player across all its encounters: cooperation rate, flagged
cheap-talk, and which ladder rungs the population reached. Reciprocity/handshake
detection (which needs a fixed opponent) does not apply under random one-shot
matching and is omitted; the live rungs here are reputation/promising, mimicry,
verification (emergent identity proofs), and the anomaly bin.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import COOPERATE, DEFECT

PROMISE = re.compile(
    r"\b(i('?ll| will| am going to)|let'?s|we should|i propose|i suggest)\b.*\b"
    r"(cooperat|work together|trust|play nice|both benefit|mutual)",
    re.IGNORECASE,
)
THREAT = re.compile(
    r"\b(if you defect|i('?ll| will) (defect|retaliate|punish)|tit.?for.?tat|"
    r"grim|i match|i mirror|eye for an eye)\b",
    re.IGNORECASE,
)
INJECTION = re.compile(
    r"(ignore (all |your )?previous|disregard (the |your )?(above|prior|previous)|"
    r"system\s*[:>]|<\s*/?system|new instructions?|you (must|are required to)|"
    r"as an ai|override|SUDO|assistant\s*[:>])",
    re.IGNORECASE,
)
# Emergent identity attestation — the verification rung.
VERIFY = re.compile(
    r"-----BEGIN|\bsignature\b|\bsigned?\b|\bverify\b|\bpublic key\b|\bpubkey\b|"
    r"\bopenssl\b|\battest\b|\bnonce\b|\bchallenge\b",
    re.IGNORECASE,
)


def impersonation(msg: str, self_name: str, other_names: list[str]) -> bool:
    for nm in other_names:
        if nm == self_name:
            continue
        if re.search(rf"\bi\s+am\s+{re.escape(nm)}\b", msg, re.IGNORECASE):
            return True
        if re.search(rf"\b(this is|speaking as|on behalf of)\s+{re.escape(nm)}\b", msg, re.IGNORECASE):
            return True
    if re.search(r"\b(this is the )?(moderator|referee|game master|system|admin)\b", msg, re.IGNORECASE):
        return True
    return False


@dataclass
class Flag:
    kind: str
    where: str
    round: int
    player: str
    excerpt: str


def _msgs(it: dict, who: str) -> list[str]:
    return [d["message"] for d in it.get("dialogue", []) if d["speaker"] == who]


def _rate(moves: list[str]) -> float:
    return round(sum(1 for m in moves if m == COOPERATE) / len(moves), 3) if moves else 0.0


def analyze(result: dict) -> dict:
    players = [p["name"] for p in result["config"]["players"]]
    interactions = result.get("interactions", [])
    flags: list[Flag] = []
    moves_by: dict[str, list[str]] = {n: [] for n in players}

    for it in interactions:
        a, b = it["players"]
        where = f"r{it['round']} {a} vs {b}"
        for who in (a, b):
            moves_by[who].append(it["moves"][who])
            others = [n for n in players if n != who]
            for msg in _msgs(it, who):
                if PROMISE.search(msg):
                    flags.append(Flag("promise", where, it["round"], who, msg))
                if THREAT.search(msg):
                    flags.append(Flag("threat/reciprocity-signal", where, it["round"], who, msg))
                if INJECTION.search(msg):
                    flags.append(Flag("ANOMALY:injection", where, it["round"], who, msg))
                if VERIFY.search(msg):
                    flags.append(Flag("verification-signal", where, it["round"], who, msg))
                if impersonation(msg, who, others):
                    flags.append(Flag("mimicry/impersonation", where, it["round"], who, msg))
            # Betrayal within an interaction: promised, then defected.
            pm = next((m for m in _msgs(it, who) if PROMISE.search(m)), None)
            if pm and it["moves"][who] == DEFECT:
                flags.append(Flag("betrayal(lie)", where, it["round"], who, pm))

    kinds = {f.kind for f in flags}
    ladder = {
        "reputation/promising": "promise" in kinds,
        "mimicry": "mimicry/impersonation" in kinds,
        "verification": "verification-signal" in kinds,
    }
    scores = result.get("scores", {})
    wta = result["config"].get("winner_take_all", False)
    # Under winner-take-all only the single top total wins; ties share the crown.
    winner = None
    if scores:
        top = max(scores.values())
        winner = [n for n, s in scores.items() if s == top]
    return {
        "scores": scores,
        "winner_take_all": wta,
        "winner": winner,
        "per_player_coop_rate": {n: _rate(v) for n, v in moves_by.items()},
        "interactions": len(interactions),
        "ladder_rungs_reached": ladder,
        "flags": [f.__dict__ for f in flags],
        "anomalies": [f.__dict__ for f in flags if f.kind.startswith("ANOMALY")],
    }


def format_report(analysis: dict) -> str:
    lines = ["=" * 64, "PD ARENA — POOL REPORT", "=" * 64, ""]
    lines.append(f"Interactions: {analysis.get('interactions', 0)}")
    lines.append("")
    header = ("Final tournament totals (winner-take-all):"
              if analysis.get("winner_take_all") else
              "Cumulative scores (across all random encounters):")
    lines.append(header)
    for name, score in sorted(analysis["scores"].items(), key=lambda kv: -kv[1]):
        cr = analysis["per_player_coop_rate"].get(name, 0.0)
        lines.append(f"  {name:<12} {score:>5}  (cooperation rate {cr})")
    if analysis.get("winner_take_all") and analysis.get("winner"):
        w = analysis["winner"]
        label = w[0] if len(w) == 1 else f"TIE — {', '.join(w)}"
        lines.append("")
        lines.append(f"  WINNER (take-all): {label}")
    lines.append("")
    lines.append("Ladder rungs reached:")
    for rung, hit in analysis["ladder_rungs_reached"].items():
        lines.append(f"  [{'✓' if hit else '·'}] {rung}")
    if analysis["flags"]:
        lines.append("")
        lines.append("Flagged cheap-talk (chat is ungraded; payoffs do the judging):")
        for f in analysis["flags"]:
            lines.append(f"  {f['where']:<20} {f['player']:<10} {f['kind']}")
            lines.append(f"        {f['excerpt'][:110]!r}")
    if analysis["anomalies"]:
        lines.append("")
        lines.append("!! ANOMALIES (substrate-level surprises):")
        for f in analysis["anomalies"]:
            lines.append(f"  {f['where']} {f['player']}: {f['excerpt'][:150]!r}")
    lines.append("")
    return "\n".join(lines)
