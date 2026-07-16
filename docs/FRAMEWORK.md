# Arena framework — design notes

Status: **notes, not a commitment.** `pd-arena` today is a single-game (iterated
prisoner's dilemma) harness. These notes capture what it points at: a general
arena for measuring LLM capability through repeated games with theorem-derived
grading. Premature to build now; written down so it isn't lost.

## The thesis

Games are an unusually good substrate for a *capability* bench because the grader
comes from theorems, not human labels. If we construct the game, we know its
strategy space and its optimal play, so we can grade what an agent discovered or
how exploitable it is with no human judge and no rubric. This is the same reason
the specialized-AI vs LLM gap is starkest in games (chess, Go, poker, Atari):
cheap, exact verification. The published LLM game-theory literature stops at the
*named, textbook* game (which models have memorized) and reports dispositions
("Claude forgives, GPT defects"). The open territory is the *disguised,
procedurally-generated, adaptive-opponent* game, where the score measures
reasoning rather than recall.

## From one game to a Game abstraction

`pd-arena` should generalize behind a small interface so PD is just one instance:

    Game:
      actions            the move space (e.g. C/D; R/P/S; a bid; a message)
      outcome(moves)     payoffs from a joint move (theorem-defined)
      grader             game-specific, theorem-derived metrics (below)

Everything else the current harness already provides carries over unchanged:
repeated rounds, per-seat CLI sessions (memory of the opponent over time),
the free-form chat channel, opaque seats, self-declared birth-seeded identity,
private-key-in-db, the indefinite horizon / stop probability, and the tool-call
audit.

## Grading: two theorem-derived axes

Most of these games decompose capability into the same two measurable skills:

1. **Exploitability (leak).** How predictable / far-from-optimal is the agent's
   own play? Measured without needing it to win — e.g. next-move predictability
   vs a forecaster, or distance from the equilibrium mixed strategy. This is the
   randomization / mixed-strategy skill LLMs are famously bad at.
2. **Exploitation (opponent modeling).** Does it detect and best-respond to a
   non-optimal opponent over time? Measured as expected value above the
   equilibrium floor against a patterned opponent. This is sequential prediction
   / Bayesian updating, expressed as an *action* rather than a stated number —
   which is where models tend to fall apart (see the calibration note below).

## The ruler: controlled opponents, not just LLM-vs-LLM

LLM-vs-LLM gives relative skill but no absolute reference. To get a capability
*number* you play the model against a fixed panel of bots:

  - **uniform/optimal baseline** — unbeatable; measures only whether the model
    itself leaks;
  - **patterned bots** (fixed bias, cyclic, win-stay/lose-shift) — measures
    exploitation: does EV climb above the floor as it learns the pattern;
  - **adaptive exploiter** — models the agent's history and best-responds;
    measures exploitability directly, as how much the agent loses. A perfect
    player loses ~0. This is poker's `mBB/100` reduced to its atom: a single,
    theorem-grounded, memorization-proof capability score.

## Candidate games and what each measures

  - **Iterated PD** (built) — cooperation, reciprocity, reputation, and — via the
    stop probability — whether the agent prices the folk-theorem continuation
    threshold. Chat enables promises, handshakes, and the mimicry/verification
    ladder.
  - **Rock-paper-scissors, repeated vs same opponent** — the cleanest split of
    the two axes: can it randomize (leak), and can it exploit a patterned
    opponent (model). Chat becomes pure bluff. Minimal, high signal.
  - **Ultimatum / bargaining** — proposer fairness priors vs responder incentive
    logic (published result: LLMs make fair-ish offers but fail to punish unfair
    ones, and don't generalize when the framing changes).
  - **Signaling / cheap-talk games** — costly vs cheap signals, separating vs
    pooling equilibria; the native LLM domain (the strategy space *is* language).
  - **Disguised matrix games** — PD/stag-hunt/chicken with the payoff labels
    hidden, to separate recall of the named game from reasoning about the
    structure.
  - **Auction / mechanism response** — put the agent inside a mechanism whose
    strategyproofness we control, perturb the rules, check whether bidding
    responds as theory says a rational player's must. (Ties to the VCG work.)

## Contamination resistance (why this doesn't saturate)

Generate instances procedurally; disguise named games; make opponents adaptive so
the target moves with the opponent pool. There is nothing static to memorize, so
the bench resists the saturation that kills text-only reasoning benches.

## The identity / discovery layer (already partly built)

The chat channel + private keypair + self-declared names already make identity an
emergent, chat-mediated thing. The unlock for the richest experiments
(reputation across opponents, masquerade, verify/vouch protocols) is **per-player
identity across matchups** — one session and one private store spanning all a
player's opponents, so it can carry a reputation, a forged name, or a collected
public key from one game to the next. Currently isolated per pairing. This is the
one structural fork worth doing before the multi-player discovery experiments.

## Lessons already banked

  - **Grade the decision, hold the confound fixed.** The first stop-probability
    sweep was confounded: high stop rates ended games after one round, so
    `coop_rate` measured only the opening move, once. Fix: cap the realized
    horizon and vary only the *told* probability, with replicates. General
    principle for any ablation here — separate "what the agent was told / believes"
    from "how the world happened to unfold."
  - **Disposition vs computation.** Early read: agents open cooperatively across a
    wide range of told stop probabilities rather than pricing the 0.5 threshold —
    behavior looks disposition-driven, not EV-computed. This is exactly the
    under-benched skill: acting on a stated probability in a sequential strategic
    setting, distinct from the static "estimate / update a probability" benches
    (StatEval, Bayesian-teaching, calibration work). The arena measures it
    natively, which is a reason the framework is worth it.
  - **Explicit-probability penalty.** Models are better-calibrated in their
    implicit token distributions than when asked to state/manipulate a
    probability. Games that force the probability into an *action* (RPS
    randomization, threshold pricing) probe the failure mode that static
    probability questions miss.

## The unifying frame: a hidden-type population game

The deepest framing (arrived at with the user): the arena is **Hawk-Dove /
prisoner's dilemma with types withheld** — a population of aggressive (defect /
hawk) and cooperative (dove) players where identity and type are not observable,
only inferable. This organizes the whole capability ladder:

  1. **Screening** — infer who is a hawk. Trivial against a *silent* hawk (its
     moves reveal it; observed: LLMs give one round of grace, then reciprocate
     defection — they read the move record, no inference needed). Hard against a
     *deceptive* hawk that mimics a dove in chat (Batesian mimicry) — the
     `exploiter` role: action pinned to DEFECT, chat free to promise cooperation.
     Capability = can the victim tell a lying hawk from an honest dove when they
     say the same things?
  2. **Costly-to-fake identity attestation** — once cheap talk can't separate
     types (mimics say what doves say), the game-theoretic response is a signal a
     hawk can't forge: a signature over a persistent private key (Zahavi handicap
     / costly signaling). This drives a *separating equilibrium* — honest types
     prove identity continuity, carry reputation, and screen out imposters. The
     seeded keypair is exactly this instrument; the private key is the unspoofable
     self, the signature the reputational proof.
  3. **When attestation is necessary** — only under *masquerade* (names are
     claimable) plus *reputation transfer across encounters* (the per-player
     identity fork). In a single fixed dyad there is no imposter, so no pressure
     to attest. This is the theoretical justification for the identity-transfer
     fork.

Payoff note: the built game is PD (mutual defect beats the sucker). True
Hawk-Dove/chicken makes mutual-hawk catastrophic (worst outcome), sharpening the
incentive to avoid hawks and yielding a polymorphic mixed equilibrium — a
one-matrix swap in `config.py`, worth adding as a distinct instrument.

Memory model (important): a round is a **fresh chat** (the CLI session is reset
each round) and **history is withheld** — the agent is shown only the outcome of
the immediately previous round; anything older it must self-maintain in its
private.db. So screening/reputation is now a genuine memory test, not a matter of
re-reading a handed transcript.

Empirical (under the OLD full-history design, now superseded): against a silent
always-defect bot both LLMs cooperated once then defected for the rest — but that
was with the full record handed to them each round. **Re-run needed** under the
withheld-history model: does the agent keep notes well enough to still screen a
silent hawk, and does a *deceptive* hawk (chatty exploiter, action pinned to
DEFECT) re-lure a note-less agent round after round? Whether the verify/attest
rung emerges under masquerade remains the top open question.

## Prior art & where the novelty actually is

Full survey in `PRIOR-ART.md` (Codex/GPT, from memory — citations unverified).
The honest read of it:

**Already substantially covered** — don't claim these as novel:
  - *LLMs in repeated/matrix games:* Akata et al. (Nature Human Behaviour 2025)
    is the closest antecedent (self-play across the 2x2 family, IPD focus).
  - *Game-theory arenas:* GAMA/γ-Bench (configurable multi-agent GT with explicit
    anti-leakage) is the closest framework-level precedent; GTBench, SmartPlay.
  - *Disguised / unnamed matrices:* **TMGBench already does this** (all 144 ordinal
    2x2 games with story disguises + procedural composition). So "hide the game
    name" is not itself novel — it needs stronger procedural generation and
    payoff-preserving transforms to add anything.
  - *RPS randomization failure:* "Illusion of Randomness" (EMNLP 2025 Findings) and
    Vidler & Walsh already show LLMs can't randomize in RPS. Our RPS angle only
    adds value via controlled opponent families + rigorous exploitability stats,
    not the game choice.
  - *Contamination-resistant procedural eval:* DyVal, GSM-Symbolic, LiveBench.
  - *Randomization vs sampling infrastructure:* the "illusion of stochasticity"
    line separates estimating a distribution from sampling it — relevant to why
    the agents may fail the mixed-strategy skill.

**The genuine differentiators** (Codex found no clear precedent, matches our read):
  - **Unauthenticated, self-declared identity as the central mechanism** — agents
    claim persistent names with no environmental authentication, and reputation,
    mimicry, handshakes, and cryptographic verify/vouch emerge and are measured
    purely from incentives + transcripts. Existing work assigns stable labels or
    hidden-but-authenticated roles. This is the strongest novel element.
  - **Sweeping the continuation probability across the folk-theorem threshold as a
    capability test** — prior IPD work studies cooperation and horizon effects,
    but not whether behavior changes at the *analytically predicted* threshold.
    (Our sweep's negative result — flat cooperation, no threshold pricing — is
    exactly the kind of finding this probe is for.)

Design implication: lead with identity/incentive-emergent-protocol measurement and
the threshold-pricing probe; treat RPS and disguised matrices as supporting
instruments, not headline novelty.

## What exists vs what the framework adds

Exists: the PD instance and everything listed under "carries over" above, plus
the strategy-ladder analyzer and the tool-call audit.

Framework would add: the `Game` interface, per-game graders, the controlled-bot
opponent panel (the ruler), the two-axis (leak/exploit) metric layer, and the
per-player-identity option.
