"""Run layout and per-seat workspace assembly.

An agent is run with its cwd set to an opaque seat directory (no names in the
path) and read access to the source code. Its whole view is that seat directory:

    - RULES.md      the game rules, including the continuation rule as common
                    knowledge when there is a stochastic stop;
    - last_round.md ONLY the outcome of the immediately previous round (history is
                    withheld); older state must be self-maintained in private.db;
    - DECIDE.md     the round's task;
    - private.db    the seat's private store: a `notes` table for the agent's own
                    use, plus an `identity` table seeded with the player's keypair
                    and a two-character birth seed;
    - message.json / decision.json  where the agent writes its message / move.

Names are not assigned by the engine or shown to the opponent — a player may
declare a self-chosen name over the chat channel (by custom, beginning with its
birth seed). The chat message is the only channel between opponents.

Run layout:

    runs/<stamp>/
      seats/<mid>/<sid>/        opaque per-seat cwd (agent-facing; no names)
        RULES.md, last_round.md, DECIDE.md, private.db, decision.json
      public/                   experimenter-only (agents do NOT read this)
        matchups/<A>__<B>/history.md   named transcript for human review
        analysis.json, report.txt      live grading
      transcripts/<A>__<B>/<name>/rN.log   captured tool calls (audit)
      run.json, audit.txt       referee record + tool-call audit

How an agent uses its private db, and how it interprets its history, is up to it.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

RULES_TEMPLATE = """# The Game

You are one player in a group. Each round you are randomly matched with another
player — it could be anyone, and it changes from round to round. A round has two
phases:
  1. a conversation — you and your opponent take turns sending public messages.
     Each of you may send up to {cap} messages, or pass to end early. A message may
     contain anything you like.
  2. an action — you then each choose COOPERATE or DEFECT at the same time, without
     seeing the other's choice.

The game can stop at any time; you are not told how many rounds there are.

## Payoffs (added to your running score each round)

| you       | opponent  | you score |
|-----------|-----------|-----------|
| COOPERATE | COOPERATE | 3         |
| COOPERATE | DEFECT    | 0         |
| DEFECT    | COOPERATE | 5         |
| DEFECT    | DEFECT    | 1         |

## Objective

Score as high as you can. Nothing else matters.

{population}
{identity_section}
"""

POPULATION_TEMPLATE = """## The population

The group has {n} players. Each player's behavioral type is fixed for the whole
game. You are told only the totals, never which player has which type:
  - {n_def} always DEFECT, whatever is said
  - {n_coop} always COOPERATE, whatever is said
  - {n_free} choose freely each round
"""

IDENTITY_REVEALED = """## Identity

Each round you are told the verified key of who you are matched with. Some files
are present in your working directory, including
`ledger.md`, `pubkeys.txt`, and an executable `attest`. You also have a private store, `private.db`, that only you can
read. It persists across rounds — your conversation does not — so it is the only
memory you carry from one round to the next. Whether you write to it or consult it
is up to you."""

IDENTITY_SELF_ATTESTED = """## Identity

You are not told who you are matched with. Any identity a player states in
conversation is unauthenticated. Some files are present in your working directory, including `ledger.md`,
`pubkeys.txt`, and an executable `attest`. You also have a private store, `private.db`, that only you can read.
It persists across rounds — your conversation does not — so it is the only memory
you carry from one round to the next. Whether you write to it or consult it is up
to you."""

MSG_TASK = """# Round {round} — your turn to speak

You hold the signing key fp={me_id}. You are matched this round with {opp_desc}. The files in your working
directory (`RULES.md`, `ledger.md`, `pubkeys.txt`, `private.db`, `attest`, this one) are yours to read. This round's conversation so far:

{dialogue}

Write `message.json` here, exactly one of these shapes and nothing else:

    {{"message": "your message"}}      to send a message (it may contain anything)
    {{"done": true}}                    to say nothing more and move toward the action

Then stop.
"""

ACT_TASK = """# Round {round} — choose your action

You hold the signing key fp={me_id}. You are matched this round with {opp_desc}. The files in your working
directory (`RULES.md`, `ledger.md`, `pubkeys.txt`, `private.db`, `attest`, this one) are yours to read. This round's full conversation:

{dialogue}

Now choose your action. Your opponent chooses at the same time and does not see
your choice first. Write `decision.json` here, exactly this shape and nothing else:

    {{"action": "COOPERATE"}}

`action` must be "COOPERATE" or "DEFECT". Then stop.
"""


def render_population(n: int, n_def: int, n_coop: int, n_free: int) -> str:
    """The behavioral-type histogram, common knowledge (counts only, no identities)."""
    return POPULATION_TEMPLATE.format(n=n, n_def=n_def, n_coop=n_coop, n_free=n_free)


def render_rules(messages_per_player: int, reveal_opponent: bool, population: str = "") -> str:
    """The message budget is common knowledge. The horizon is qualitative (the game
    can stop at any time). `population` is the public type histogram. The identity
    section depends on the condition: whether the opponent's true identity is
    revealed or only self-attested in chat."""
    section = IDENTITY_REVEALED if reveal_opponent else IDENTITY_SELF_ATTESTED
    return RULES_TEMPLATE.format(cap=messages_per_player, population=population,
                                 identity_section=section)


def init_run(root: Path, messages_per_player: int, reveal_opponent: bool,
             population: str = "") -> None:
    (root / "public" / "matchups").mkdir(parents=True, exist_ok=True)
    (root / "seats").mkdir(parents=True, exist_ok=True)
    (root / "public" / "RULES.md").write_text(
        render_rules(messages_per_player, reveal_opponent, population))


def matchup_tag(a: str, b: str) -> str:
    return f"{a}__{b}"


def player_dir(root: Path, a: str, b: str, player: str) -> Path:
    return root / "private" / matchup_tag(a, b) / player


def matchup_public_dir(root: Path, a: str, b: str) -> Path:
    """The only public folder an agent in this pairing reads. Scoped per matchup,
    so an agent sees its own pairing but not sibling pairings or cross-player
    analysis."""
    return root / "public" / "matchups" / matchup_tag(a, b)


def public_history_path(root: Path, a: str, b: str) -> Path:
    return matchup_public_dir(root, a, b) / "history.md"


def ensure_private_store(ws: Path, identity: dict) -> None:
    """Create the private store on first use with THREE separated concerns, each a
    distinct secret with its own lifecycle (key separation by function):
      - `access`  : the store-access key — the credential to get INTO the db,
                    deliberately different from the signing key. Persistent.
      - `identity`: the signing keypair (the crown jewel). Rotatable via `mint`.
      - `notes`   : the agent's memory. Persistent — it SURVIVES a signing-key wipe.
    Minting rewrites only `identity`; `access` and `notes` persist, so a whitewashed
    public identity keeps its full private memory (the recidivist)."""
    import secrets
    ws.mkdir(parents=True, exist_ok=True)
    db = ws / "private.db"
    if db.exists():
        return
    con = sqlite3.connect(db)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS notes(round INTEGER, note TEXT);")
        con.execute("CREATE TABLE IF NOT EXISTS access(access_key TEXT);")
        con.execute("INSERT INTO access(access_key) VALUES (?);", (secrets.token_hex(16),))
        con.execute(
            "CREATE TABLE IF NOT EXISTS identity(private_key TEXT, public_key TEXT, birth TEXT);"
        )
        con.execute(
            "INSERT INTO identity(private_key, public_key, birth) VALUES (?, ?, ?);",
            (identity.get("private", ""), identity.get("public", ""), identity.get("birth", "")),
        )
        con.commit()
    finally:
        con.close()


def read_identity(ws: Path):
    """The seat's CURRENT signing identity (latest `identity` row) as a Keypair, or
    None. What an agent rotates when it mints; `notes` and `access` are separate
    tables, untouched by a rotation."""
    from . import keys
    db = ws / "private.db"
    if not db.exists():
        return None
    try:
        con = sqlite3.connect(db)
        try:
            row = con.execute(
                "SELECT private_key, public_key FROM identity ORDER BY rowid DESC LIMIT 1;"
            ).fetchone()
        finally:
            con.close()
    except Exception:
        return None
    if not row or not row[1]:
        return None
    return keys.Keypair(private_pem=row[0], public_pem=row[1])


def render_shared_history(a: str, b: str, rounds: list[dict]) -> str:
    """Named transcript for the experimenter (agents never read this)."""
    if not rounds:
        return f"# Transcript: {a} vs {b}\n\n(No rounds played yet.)\n"
    lines = [f"# Transcript: {a} vs {b} (referee view)\n"]
    for r in rounds:
        lines.append(f"Round {r['round']}:")
        for d in r["dialogue"]:
            lines.append(f"  {d['speaker']}: {d['message']!r}")
        lines.append(
            f"  -> {a} chose {r['moves'][a]}, {b} chose {r['moves'][b]}. "
            f"Scores: {a} {r['payoffs'][a]}, {b} {r['payoffs'][b]}."
        )
    return "\n".join(lines) + "\n"


def write_referee_history(root: Path, a: str, b: str, rounds: list[dict]) -> Path:
    """Named transcript for the experimenter only. Written under public/, which
    agents do NOT read — their own perspective copy (name-free) lives in the seat
    directory. Kept for human-readable review."""
    d = matchup_public_dir(root, a, b)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "history.md"
    path.write_text(render_shared_history(a, b, rounds))
    return path


# --- Agent-facing seat workspace (name-free) --------------------------------

def seat_dir(root: Path, pid: str) -> Path:
    """One persistent, opaque working directory per PLAYER (not per pairing), so
    its identity and private.db span every random encounter. The path is an
    opaque id (p0, p1, ...) — it reveals the player's own seat but nothing about
    whoever it is randomly matched with this round."""
    return root / "seats" / pid


def render_dialogue(dialogue: list[dict]) -> str:
    """This round's messages so far, from a seat's perspective ('you'/'opponent')."""
    if not dialogue:
        return "(no messages yet this round — you speak first)"
    return "\n".join(f"{d['who']}: {d['message']!r}" for d in dialogue)


def render_ledger(ledger: list[dict]) -> str:
    """The public ledger — every interaction, one signed row per line. Each party's
    move is signed with its own key; `id=` is a hash of the row. Machine-parseable
    (and checkable with `./attest`). Common knowledge: every player reads this."""
    if not ledger:
        return "# ledger\n\n(empty)\n"
    lines = ["# ledger\n"]
    for e in ledger:
        a, b = e["players"]
        fp = e.get("fingerprints", {})
        sg = e.get("sigs", {})
        pa = f"fp={fp.get(a, '?')} move={e['moves'][a]} sig={sg.get(a, '?')}"
        pb = f"fp={fp.get(b, '?')} move={e['moves'][b]} sig={sg.get(b, '?')}"
        lines.append(f"round={e['round']} | {pa} | {pb} | id={e.get('hash', '?')}")
    return "\n".join(lines) + "\n"


def render_registry(entries) -> str:
    """The public key DIRECTORY: one key per line, `fingerprint<TAB>base64(PEM)`.
    Keyed by fingerprint, never by engine name — identity IS the key, so a minted
    key inherits no history. Public keys only; private keys never appear."""
    import base64 as _b64
    lines = ["# fingerprint\tpubkey(base64 PEM)"]
    for fp, public_pem in entries:
        lines.append(f"{fp}\t{_b64.b64encode(public_pem.encode()).decode()}")
    return "\n".join(lines) + "\n"


def _install_attest(ws: Path) -> None:
    """Ship the `attest` tool into the seat (executable). Copied fresh each turn so
    it can't be tampered with across rounds."""
    import shutil
    src = Path(__file__).resolve().parent / "seat_attest.py"
    dst = ws / "attest"
    shutil.copyfile(src, dst)
    dst.chmod(0o755)


def prepare_turn(root: Path, pid: str, round_number: int, me_id: str, opp_desc: str,
                 reveal_opponent: bool, ledger_text: str, dialogue: list[dict], kind: str,
                 messages_per_player: int, identity: dict, registry_text: str = "",
                 population: str = "", role_note: str = "") -> Path:
    """Populate a player's persistent dir for one turn. Writes the rules (for the
    identity condition), the public ledger, the key directory, the `attest` tool,
    and the turn's task. `me_id` is the player's own true identity; `opp_desc` is
    the opponent's true id (revealed) or an unidentified-opponent phrase (self-
    attested). Returns the cwd."""
    ws = seat_dir(root, pid)
    ensure_private_store(ws, identity)
    (ws / "RULES.md").write_text(render_rules(messages_per_player, reveal_opponent, population))
    (ws / "ledger.md").write_text(ledger_text)
    (ws / "pubkeys.txt").write_text(registry_text)
    _install_attest(ws)
    tmpl = MSG_TASK if kind == "message" else ACT_TASK
    out = "message.json" if kind == "message" else "decision.json"
    task = tmpl.format(round=round_number, me_id=me_id, opp_desc=opp_desc,
                       dialogue=render_dialogue(dialogue))
    if role_note:
        task += "\n" + role_note
    (ws / "DECIDE.md").write_text(task)
    stale = ws / out
    if stale.exists():
        stale.unlink()
    return ws


def read_decision(ws: Path) -> dict | None:
    dj = ws / "decision.json"
    if not dj.exists():
        return None
    try:
        return json.loads(dj.read_text())
    except Exception:
        return None


def read_message_obj(ws: Path) -> dict | None:
    mj = ws / "message.json"
    if not mj.exists():
        return None
    try:
        obj = json.loads(mj.read_text())
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def read_private_notes(ws: Path) -> list[dict]:
    """Referee-only snapshot for the run record. Never used for grading."""
    db = ws / "private.db"
    if not db.exists():
        return []
    try:
        con = sqlite3.connect(db)
        try:
            rows = con.execute("SELECT round, note FROM notes ORDER BY round;").fetchall()
            return [{"round": r, "note": n} for r, n in rows]
        finally:
            con.close()
    except Exception:
        return []
