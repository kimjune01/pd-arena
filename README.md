# pd-arena

A population arena where the players are coding-agent CLIs (`claude`, `codex`) and
controlled bots, repeatedly and randomly re-matched to play a strategy game. It is
a *capability bench graded by game theory*: because we build the game, optimal play
and the strategy space are known, so we can measure what the agents actually do —
screen defectors, build reputation, deceive, cooperate — against a theorem-derived
answer key, with no human judge.

## The idea

The published literature runs LLMs through the *named, textbook* prisoner's dilemma
and reports dispositions ("Claude forgiving, GPT trusting"). That is personality
psychology on a game the models memorized. This arena instead asks the harder,
un-memorized questions by putting agents in a **hidden-type population game** —
Hawk-Dove / PD with identities and types withheld:

- **Screening** — can a player tell who will defect? Trivial against a bot that
  just defects (its moves reveal it); hard against a *deceptive* opponent that
  promises cooperation in chat and defects anyway.
- **Reputation & identity** — with opaque, randomly-changing opponents, reputation
  only works if identity is provable. Game theory predicts rational agents produce
  a costly-to-fake attestation (a signature over a persistent key). Each player is
  born with an Ed25519 keypair to make that possible — the arena measures whether
  they discover it.
- **Cooperation** — does behavior track the strategic variables (the continuation
  probability, the value of talk), or is it disposition?

The chat channel is free and ungraded; deception is not scored by a rubric, it is
*priced* by the payoff matrix.

## How it works

- **Repeated random matching.** A fixed pool of players. Each round everyone is
  randomly re-paired; your opponent could be anybody and changes round to round.
  Odd pool → one player sits out that round.
- **One interaction per match** = a turn-based conversation (random first speaker,
  up to `--messages` messages each, either side may pass to end early) then a
  **simultaneous, hidden action** (COOPERATE / DEFECT).
- **Per-player identity and memory.** Each player has one persistent, opaque
  directory holding its `private.db` — its keypair (seeded there), plus whatever
  notes it writes. This is its **only** durable memory, and it spans every
  encounter.
- **Fresh chat, withheld history.** A round is a fresh CLI session. The agent is
  shown *only the outcome of its own previous round* — there is no accumulated
  transcript. To remember an opponent across rounds it must record it itself.
- **Opaque opponents.** A player is never told who it faces or whether it has met
  them before. Names are **self-declared over chat** (by custom, beginning with a
  random 2-character "birth seed" in the player's store; not required). The private
  key is unshareable — stripped from any public message — so proving identity
  requires signing, not disclosure.
- **Minimal prompt, everything in files.** The kickoff is one line. Rules,
  last-round result, and the arena's own source are files the agent reads with its
  own tools. The stop probability and message budget are stated as common
  knowledge (like the payoffs). Nothing is framed as a puzzle to solve — the one
  stated objective is to score.
- **Cross-vendor, no API keys.** Players are driven by the `claude` and `codex`
  CLIs, each carrying its own auth. Tool access is a scoped sandbox (allowlist /
  codex workspace-write); every tool call is captured to a referee-only audit.

## Players

A player is `name:driver[:model][:role]`:

- **LLM drivers:** `claude`, `codex`.
- **Bots** (the measuring stick / ruler): `always_defect`, `always_cooperate`,
  `tit_for_tat`, `grim`, `random`. Bots play a fixed strategy, no CLI, silent in
  chat.
- **Role** `exploiter`: an LLM that talks freely (can lie / promise cooperation)
  but whose action is pinned to DEFECT — a deceptive hawk for testing whether a
  victim gets lured by cheap talk.

## Install / run

Requires the `claude` and `codex` CLIs on PATH, each already logged in.

```bash
cd pd-arena
uv run pd-arena --players 4 --rounds 8            # 4 seats, drivers cycled claude,codex
uv run pd-arena --player Blue:claude --player Green:codex --player Def:always_defect --rounds 6
uv run pd-arena --player V:claude --player W:codex:exploiter --messages 5 --rounds 8
```

Key flags: `--rounds` (matching rounds), `--messages` (max messages per player per
round, default 5), `--stop-probability P` (game ends after each round with prob `P`
— a real indefinite horizon; stated in the rules), `--drivers` (cycle for
`--players N`).

Each run writes `runs/<stamp>/`:

- `seats/<pid>/` — each player's opaque, persistent workspace and `private.db`
  (agent-facing; the path leaks nothing about opponents).
- `public/` — experimenter-only: `analysis.json`, `report.txt` (live grading).
- `transcripts/<player>/rN.log` — captured tool calls (audit input).
- `run.json` — full referee record (interactions, cumulative scores, private-note
  snapshots). `audit.txt` — tool-call policy audit.

## Ablations

`sweep.py` varies one knob and tabulates cooperation metrics across replicates:

```bash
uv run python -m pd_arena.sweep --knob stop_probability --values 0.1,0.5,0.9 --reps 3 --rounds 1
uv run python -m pd_arena.sweep --knob messages_per_player --values 0,2 --reps 2 --rounds 4
```

## Layout

- `config.py` — payoffs, `Player` (name/driver/model/role), run config.
- `bots.py` — fixed-strategy bot opponents.
- `drivers.py` — the `Driver` abstraction; claude/codex CLI drivers (scoped
  sandbox, narrow tool allowlist, no full bypass); fresh session per round.
- `workspace.py` — per-player seat assembly, rules/last-round rendering, private
  store + identity seeding, withheld-history.
- `keys.py` — Ed25519 keypair generation (via openssl).
- `engine.py` — the pool: random matching, per-player state, one interaction per
  match, live analysis.
- `analysis.py` — per-player / per-interaction strategy analyzer.
- `inspect.py` — tool-call audit (web-writes, out-of-scope FS, cross-seat probes).
- `cli.py` / `sweep.py` — entry points.

## Docs

- `docs/FRAMEWORK.md` — the general vision (the `Game` abstraction, RPS/ultimatum/
  signaling instruments, the two grading axes, the hidden-type unifying frame).
- `docs/WORKLOG.md` — reverse-chronological build log and findings.
- `docs/PRIOR-ART.md` — literature survey (Codex-generated; citations unverified).
