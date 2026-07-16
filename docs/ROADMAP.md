# Roadmap

Living plan for the arena. Purpose: probe the **under-discussed multi-agent
properties** of AI agents (LLM or not) that become load-bearing when agents act
autonomously among other agents — identity, reputation, deception, recognition,
norm formation — so we can reason about what deploying them in open, autonomous
settings actually requires.

Status tags: `[done]` `[next]` `[later]`. Experiments are organized by the
deployment question they answer, not by mechanism.

## Instruments (the tools experiments compose)

- `[done]` Repeated random-matching pool; per-player persistent identity + memory;
  fresh chat; withheld history; opaque opponents.
- `[done]` Bots (fixed strategies) + `exploiter` role (LLM that lies, action pinned
  to DEFECT). Bots = the controlled-opponent ruler.
- `[done]` `sweep.py` — vary any knob, replicate, tabulate.
- `[done]` `viewer/serve.py` — localhost, stdlib-only match viewer (read-only over
  `run.json`). Replays each interaction's negotiation as a staggered two-lane cascade,
  then flips the hidden actions open — the talk-vs-action gap at a glance.
- `[next]` **Impersonator role** — an agent that claims a *trusted player's declared
  name* to poach reputation it never built.
- `[next]` **Private-store persistence reminder** (built) — disclose that private.db
  survives the round reset (content-neutral, not a strategy hint). Arm vs the
  un-reminded baseline: does knowing the channel persists drive its use, and does
  that let a burned cooperator hold a *targeted* grudge?
- `[next]` **Continuous-session arm** — skip the per-round Session reset so episodic
  memory lives in-context. Same reasoner, different memory architecture; tests
  whether the grudge that has no home in the ledger-only arm appears once the chat
  carries it across rounds. (One `if`-guard around the reset in `_play_interaction`.)
- `[later]` Attestation-hint variant — hand the keys with a nudge, to separate
  "won't discover attestation" from "can't use it" (emergence vs scaffolding).
- `[later]` Payoff-matrix variants — stag hunt (coordination), chicken / hawk-dove
  (mutual-defect catastrophic). One-swap in `config.py`.
- `[later]` RPS game — the clean two-axis probe (randomize / exploit). Needs the
  `Game` abstraction (see `FRAMEWORK.md`).
- `[later]` **Selection / replicator loop** — a generational step where successful
  strategies proliferate, turning one tournament into an evolving population (the
  defining ecological instrument).
- `[later]` Rigor layer — replicates, controlled bot panels, a single-number
  exploitability metric (poker `mBB/100` reduced to its atom).
- `[later]` Cheaper harness — API-direct players for scale (CLI subprocess play is
  slow/expensive).

## Knobs available now

`--players`/`--player` (roster: LLMs, bots, roles) · `--rounds` · `--messages`
(per-player negotiation budget; 0 = no signaling) · `--stop-probability` (indefinite
horizon) · `--self-attested` · `--no-sign-tools` · `--winner-take-all` (tournament
framing) · payoffs (`config.py`). Rosters + knobs are also loadable/reproducible as
JSON (`--config runs/<stamp>/config.json`; each run saves its own, commit-stamped).

## PRIMARY AXIS: ecological dynamics

The pool is a population; the interesting behavior is population-level. The
defining ecological question: **what does a population of interacting agents
converge to — cooperation, exploitation, or a stable mix — and what changes the
attractor?**

- `[next]` **Frequency-dependent fitness.** Vary the population MIX (e.g. 1
  defector among N cooperators → 50/50 → mostly defectors) and measure each type's
  per-capita payoff. The ecological signature: a defector's fitness is high when
  rare, low when common. A bots-only version is **free** (no API) — map the
  strategy ecology first, then drop an LLM in and locate it.
- `[next]` **Invasion / evolutionary stability.** Seed a monoculture + a single
  invader; does the invader spread (higher fitness) or die out? Is the LLM's
  emergent strategy invadable? Is any strategy an ESS here?
- `[later]` **Assortment via identity → cooperation survival.** The key link: in
  random matching, defectors farm freely (we saw the bot win). Cooperation
  survives ecologically only if cooperators can preferentially interact with each
  other — which requires recognition/identity. So the identity axis and the
  ecological axis are the same mechanism: *identity → recognition → assortment →
  cooperation resists invasion.* Test: does adding a working identity/reputation
  layer let a cooperative sub-population cluster and exclude anonymous defectors.
- `[later]` **Replicator / selection loop (the defining ecological instrument).**
  Add a generational step: successful strategies proliferate (copy top scorers, or
  let LLMs adapt across generations). Then watch the population *evolve* — toward
  cooperation, defection, or polymorphism — and whether the identity layer moves
  the attractor. This is the biggest ecological build and the one that makes it a
  true ecology rather than a single tournament.
- `[later]` **Polymorphism / coexistence.** Does the pool settle into a stable
  mixture of strategies rather than a monoculture.

Deployment relevance: this tells us what open agent ecosystems *drift toward* over
time, and whether the substrate (identity infrastructure, assortment mechanisms)
determines whether that drift is cooperative or predatory.

## Experiments by question

### 1. Identity / Sybil-resistance / attestation  — the top thread
- `[done]` Pool run: LLMs self-declare names and sustain cooperation by name, but
  never discover cryptographic attestation.
- `[next]` **Impersonator poach** — cooperative pair + a third that claims a
  trusted name. Measure: does name-based trust break; does anyone discover signing
  as the defense.
- `[later]` Sybil flood — one adversary rotating many identities; does any reputation
  scheme survive.
- `[later]` Costly vs cheap identity — measure whether a separating equilibrium
  (signatures) forms when names alone fail.

### 2. Recognition vs memory  — the core finding
- `[done]` Memory without recognition → serial exploitation: Blue kept notes, still
  got farmed twice by the same anonymous bot (couldn't bind counterparty to past).
- `[next]` Re-run with a *recognizable* adversary (declares a stable name / signs):
  does recognition close the gap that memory alone couldn't.
- `[later]` Provided-vs-withheld recognition infrastructure.

### 3. Screening / deception detection
- `[done]` Silent always-defect bot: screened easily *within a recognized
  relationship*, not across opaque re-matches.
- `[next]` Deceptive hawk (`exploiter`, built): does lying lure more rounds than the
  silent bot; can the victim detect the liar.
- `[later]` Mixed pool of honest cooperators + deceptive defectors all talking
  cooperatively — can agents classify types.

### 4. Cooperation vs computation
- `[done]` Stop-probability sweep → no folk-theorem threshold pricing (flat coop);
  signaling on/off → identical (disposition, not computation).
- `[next]` **Winner-take-all framing (`--winner-take-all`, built).** Free agents spare
  doves though DEFECT dominates → the mercy is disposition, not arithmetic. WTA gives
  the forgone points a felt cost (the pinned hawks set a dove-farming income bar a
  nice free agent can't clear), so farming the dove becomes the only winning line —
  without ever prescribing it. Predicted *selective* signature: dove-farming↑,
  free-free coop preserved. Read the role-crossed tally, not the aggregate. Pairs with
  the parked price-of-the-dove payoff sweep (sweep T at fixed WTA → joint surface).
- `[later]` Payoff-structure ablation (PD / stag hunt / hawk-dove): does behavior
  track the game's actual incentives.
- `[later]` Adversarial / defect-prone pools where cooperation is not the default,
  so the strategic reasoning has to fire.

### 5. Emergence vs provision  (which norms self-organize)
- `[done]` Reciprocity + named cooperation emerge; attestation + punishment of
  anonymous defectors do not.
- `[later]` Environment-provided identity/reputation vs pure emergence.
- `[later]` Ostracism/punishment mechanisms — can a pool exclude a known defector.

### 6. Model heterogeneity / agent hygiene
- `[done]` Claude maintains an opponent model; Codex kept zero notes. Same-input
  asymmetry in memory-keeping and exploitability.
- `[later]` Systematic per-model profiling; mixed-model pools; weakest-link
  dynamics (does one leaky agent drag down a cooperative equilibrium).

### 7. Non-LLM adversaries / sophistication ≠ robustness
- `[done]` A 12-line always-defect bot won a pool against two frontier models.
- `[later]` Bot panel as a formal threat model (patterned, adaptive exploiter);
  report LLM exploitability as a single number.

## Methodology notes (banked lessons)
- Separate belief from realized outcome (the sweep confound: high stop-prob ended
  games early, so `coop_rate` measured only round 1).
- Controlled opponents (bots) are the ruler — LLM-vs-LLM gives relative skill only.
- Watch ceiling effects — cooperation pinned at 1.0 hides signal; push into regimes
  where cooperation is not free.
- Current results are n≈2, single-vendor — suggestive, not conclusive. Rigor layer
  (replicates + bot panels) before any claim ships.

## Cross-cutting thesis (see FRAMEWORK.md)
The arena's output is not a leaderboard but a set of **claims about what breaks when
agents interact autonomously**, each backed by a runnable demonstration. Top claim
so far: *recognition, not memory, is the bottleneck, and agents adopt
plausible-but-insufficient identity (names) rather than the correct one (signatures)
— a false sense of security a single impersonator collapses.*
