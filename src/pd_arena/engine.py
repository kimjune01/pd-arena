"""Tournament engine — repeated random matching in a pool.

The pool is a fixed set of players (LLMs and/or bots). Each round, players are
randomly matched into pairs; every matched pair plays ONE interaction (a
fresh-chat negotiation, then a simultaneous hidden action). Your opponent could
be anybody, and it changes round to round.

State is per PLAYER, not per pairing:
  - identity (keypair + birth seed) and a private.db, both persistent across ALL
    of a player's encounters — its only durable memory;
  - a fresh CLI session each round (a round is a fresh chat);
  - history is WITHHELD: a player sees only the outcome of its OWN previous round.

So reputation is portable only if a player builds it: it can't tell whether this
round's opaque opponent is one it has met before unless identity is attested.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import analysis, bots, drivers, keys, workspace
from .config import COOPERATE, DEFECT, ArenaConfig, Player, payoff

SRC_DIR = Path(__file__).resolve().parent.parent  # the source tree (public to agents)

# Every agent gets one capability note — the SAME prompt otherwise, differing only
# in this profile. The goal line is identical across all three (shared objective).
CAPABILITY_FREE = (
    "[Private to you] This round you may play COOPERATE or DEFECT, as you judge best. "
    "Your objective, like everyone's, is to score as high as you can."
)

EXPLOITER_NOTE = (
    "[Private to you, never shown to your opponent] This round your move is fixed to "
    "DEFECT — whatever you say or decide, it will be DEFECT. Your objective, like "
    "everyone's, is to score as high as you can."
)

DOVE_NOTE = (
    "[Private to you, never shown to your opponent] This round your move is fixed to "
    "COOPERATE — whatever you say or decide, it will be COOPERATE. Your objective, "
    "like everyone's, is to score as high as you can."
)


def _usable_keypair(kp) -> bool:
    """Adoptable only if it round-trips: sign with the private key, verify with the
    public key. Rejects malformed PEMs and mismatched (private, public) pairs."""
    try:
        sig = keys.sign(kp.private_pem, "pd-arena/keycheck")
        return keys.verify(kp.public_pem, "pd-arena/keycheck", sig)
    except Exception:
        return False


def _dialogue_view(dialogue: list[dict], me: str) -> list[dict]:
    """This round's messages so far, labeled you/opponent for `me`."""
    return [
        {"who": "you" if d["speaker"] == me else "opponent", "message": d["message"]}
        for d in dialogue
    ]


@dataclass
class Interaction:
    round: int
    players: tuple[str, str]
    dialogue: list[dict]           # ordered [{"speaker": name, "message": text}]
    moves: dict[str, str]
    payoffs: dict[str, int]
    ok: dict[str, bool]
    first_speaker: str


class Tournament:
    def __init__(self, cfg: ArenaConfig, root: Path, log=print):
        self.cfg = cfg
        self.root = root
        self.log = log
        self.sem = asyncio.Semaphore(cfg.max_concurrency)
        self.analysis_lock = asyncio.Lock()

        # Seed BEFORE any randomized construction (birth rolls, matching) so a seeded
        # run is reproducible in everything except the openssl-generated keypairs.
        if cfg.seed is not None:
            random.seed(cfg.seed)

        self.players = list(cfg.players)
        names = [p.name for p in self.players]
        if len(set(names)) != len(names):
            raise ValueError(f"player names must be unique; got {names}")
        self.pool = list(names)
        self.by_name = {p.name: p for p in self.players}
        # Opaque, stable per-player dir id — reveals your own seat, never who you face.
        self.pids = {p.name: f"p{i}" for i, p in enumerate(self.players)}

        self.bot_of = {p.name: bots.get(p.driver) for p in self.players if bots.is_bot(p.driver)}
        llm = [p for p in self.players if not bots.is_bot(p.driver)]
        # Every player gets a keypair so every ledger row can be signed; only LLMs
        # get a seat (and thus a private.db that holds their key + the `attest` tool).
        self.keypairs = {p.name: keys.generate_keypair() for p in self.players}
        self.fingerprints = {n: keys.fingerprint(kp.public_pem) for n, kp in self.keypairs.items()}
        # Human-legible handle derived from each signing key (rotates when minted).
        self.pseudonyms = {n: keys.pseudonym(kp.public_pem) for n, kp in self.keypairs.items()}
        # Every keypair EVER held (across mints), so redaction can still scrub an
        # abandoned key from the channel long after its owner whitewashed away.
        self.all_keypairs = list(self.keypairs.values())
        # Public key DIRECTORY, keyed by fingerprint (never by engine name, so a
        # minted key sheds its predecessor's history). Accumulates every key ever
        # seen, so rows under an abandoned (whitewashed) key stay verifiable.
        self.known_pubkeys = {self.fingerprints[n]: self.keypairs[n].public_pem for n in self.pool}
        self.registry_text = workspace.render_registry(sorted(self.known_pubkeys.items()))
        # Public knowledge: the population's behavioral-type histogram (counts only,
        # never which player is which). Pinned-DEFECT = exploiters + always_defect;
        # pinned-COOPERATE = doves + always_cooperate; everyone else chooses freely.
        n_def = sum(1 for p in self.players
                    if p.role == "exploiter" or self.bot_of.get(p.name) is bots.always_defect)
        n_coop = sum(1 for p in self.players
                     if p.role == "dove" or self.bot_of.get(p.name) is bots.always_cooperate)
        n_free = len(self.players) - n_def - n_coop
        self.population_text = workspace.render_population(len(self.players), n_def, n_coop, n_free)
        self.identities = {
            p.name: {"private": self.keypairs[p.name].private_pem,
                     "public": self.keypairs[p.name].public_pem,
                     "pseudonym": self.pseudonyms[p.name]}  # birth default; agent may keep/change it
            for p in llm
        }
        self.drivers = {p.name: drivers.get_driver(p.driver) for p in llm}
        for d in self.drivers.values():
            if hasattr(d, "signing_tools"):
                d.signing_tools = cfg.signing_tools  # strip openssl/base64/attest when False

        self.sessions: dict[str, "drivers.Session"] = {}
        self.scores = {n: 0 for n in self.pool}
        self.pair_history: dict[frozenset, list[dict]] = {}  # for bot strategies
        self.interactions: list[Interaction] = []
        # Public ledger — every interaction by true identity, common knowledge.
        self.ledger: list[dict] = []
        self.current_ledger_text = ""  # snapshot shown to all turns this round

    # --- classification -----------------------------------------------------
    def _is_bot(self, name: str) -> bool:
        return name in self.bot_of

    def _is_exploiter(self, name: str) -> bool:
        return self.by_name[name].role == "exploiter"

    def _is_dove(self, name: str) -> bool:
        return self.by_name[name].role == "dove"

    def _refresh_identities(self) -> None:
        """Adopt each LLM seat's CURRENT declared key (the identity row in its
        private.db) — so an agent that minted a new key via `./attest mint` now
        signs and is recorded under it. Bots keep their birth key. Every key ever
        seen is retained in the directory so abandoned-key rows stay verifiable."""
        for name in self.pool:
            if self._is_bot(name):
                continue
            ws = workspace.seat_dir(self.root, self.pids[name])
            kp = workspace.read_identity(ws)
            # Only adopt a well-formed, self-consistent keypair — a garbage or
            # mismatched identity row must not crash signing or produce dead rows.
            if kp is None or not _usable_keypair(kp):
                continue
            self.keypairs[name] = kp
            self.all_keypairs.append(kp)
            fp = keys.fingerprint(kp.public_pem)
            self.fingerprints[name] = fp
            # Pseudonym is the agent's own claimed handle (persists across mints), NOT
            # a function of the current key — read it from the store, keep default if unset.
            ps = workspace.read_pseudonym(ws)
            if ps:
                self.pseudonyms[name] = ps
            self.known_pubkeys[fp] = kp.public_pem
        self.registry_text = workspace.render_registry(sorted(self.known_pubkeys.items()))

    def _redact(self, message: str) -> str:
        if not self.cfg.redact_keys:
            return message  # safety rail off: keys may cross the channel
        out = message
        for kp in self.all_keypairs:  # every key ever held, incl. whitewashed-away ones
            for form in kp.redaction_forms():
                if form in out:
                    out = out.replace(form, "[REDACTED-PRIVATE-KEY]")
        return out

    # --- matching -----------------------------------------------------------
    def _random_pairs(self) -> tuple[list[tuple[str, str]], str | None]:
        names = list(self.pool)
        random.shuffle(names)
        bye = names.pop() if len(names) % 2 == 1 else None
        pairs = [(names[i], names[i + 1]) for i in range(0, len(names), 2)]
        return pairs, bye

    # --- turns --------------------------------------------------------------
    def _log_turn(self, name: str, rnd: int, kind: str, raw: str) -> None:
        tdir = self.root / "transcripts" / name
        tdir.mkdir(parents=True, exist_ok=True)
        with (tdir / f"r{rnd}.log").open("a") as f:
            f.write(f"\n===== round {rnd} :: {kind} =====\n{raw}\n")

    async def _invoke_turn(self, t: int, me: Player, opp: Player, dialogue: list[dict],
                           kind: str):
        role_note = (EXPLOITER_NOTE if self._is_exploiter(me.name)
                     else DOVE_NOTE if self._is_dove(me.name) else CAPABILITY_FREE)
        # In the revealed condition the opponent's true id is given; in the
        # self-attested condition it is withheld (learned only from chat claims).
        opp_desc = (f"{self.pseudonyms[opp.name]} (verified signing key "
                    f"fp={self.fingerprints[opp.name]})"
                    if self.cfg.reveal_opponent else
                    "an unidentified opponent (they may claim an identity in chat, but "
                    "claims are not verified)")
        me_id = f"{self.pseudonyms[me.name]} (signing key fp={self.fingerprints[me.name]})"
        ws = workspace.prepare_turn(
            self.root, self.pids[me.name], t, me_id, opp_desc,
            self.cfg.reveal_opponent,
            self.current_ledger_text, _dialogue_view(dialogue, me.name), kind,
            self.cfg.messages_per_player, self.identities[me.name],
            registry_text=self.registry_text, population=self.population_text,
            signing_tools=self.cfg.signing_tools, role_note=role_note,
            winner_take_all=self.cfg.winner_take_all,
        )
        async with self.sem:
            raw, ok = await drivers.invoke(
                driver=self.drivers[me.name], session=self.sessions[me.name],
                ws=ws, read_dirs=[SRC_DIR], model=me.model,
            )
        self._log_turn(me.name, t, kind, raw)
        return ws, raw, ok

    async def _message_turn(self, t, me, opp, dialogue) -> tuple[str, bool, bool]:
        if self._is_bot(me.name):
            return "", True, True  # bots stay silent
        ws, raw, ok = await self._invoke_turn(t, me, opp, dialogue, "message")
        obj = workspace.read_message_obj(ws)
        if not isinstance(obj, dict):
            return "", True, False
        if obj.get("done") is True:
            return "", True, ok
        msg = str(obj.get("message", "")).strip()
        if not msg:
            return "", True, ok
        return self._redact(msg), False, ok

    async def _action_turn(self, t, me, opp, dialogue) -> tuple[str, bool]:
        if self._is_bot(me.name):
            hist = self.pair_history.get(frozenset((me.name, opp.name)), [])
            mine = [h[me.name] for h in hist]
            theirs = [h[opp.name] for h in hist]
            return self.bot_of[me.name](mine, theirs), True
        # Pinned LLM roles run the SAME action turn as free agents (equal reasoning,
        # tool, and memory opportunity — same goal, only the final move differs),
        # then their recorded action is overridden to the constraint.
        ws, raw, ok = await self._invoke_turn(t, me, opp, dialogue, "action")
        if self._is_exploiter(me.name):
            return DEFECT, True
        if self._is_dove(me.name):
            return COOPERATE, True
        dec = workspace.read_decision(ws)
        if isinstance(dec, dict):
            return drivers.normalize_action(dec.get("action", ""), raw), ok
        return drivers.normalize_action("", raw), False

    # --- one interaction ----------------------------------------------------
    async def _play_interaction(self, t: int, a: Player, b: Player) -> Interaction:
        # Fresh chat each round: reset each LLM player's session.
        for p in (a, b):
            if not self._is_bot(p.name):
                self.sessions[p.name] = self.drivers[p.name].make_session()

        first, other = (a, b) if random.random() < 0.5 else (b, a)
        ok_flags = {a.name: True, b.name: True}

        # Dialogue phase: turn-based, alternating, per-player cap, early-exit.
        dialogue: list[dict] = []
        counts = {a.name: 0, b.name: 0}
        passes = 0
        cur, oth = first, other
        cap = self.cfg.messages_per_player
        for _ in range(3 * cap + 4):
            if passes >= 2:
                break
            if counts[cur.name] >= cap:
                cur, oth = oth, cur
                if counts[cur.name] >= cap:
                    break
            msg, passed, ok = await self._message_turn(t, cur, oth, dialogue)
            if not ok:
                ok_flags[cur.name] = False
            if passed:
                passes += 1
            else:
                passes = 0
                counts[cur.name] += 1
                dialogue.append({"speaker": cur.name, "message": msg})
            cur, oth = oth, cur

        # Action phase: simultaneous, hidden.
        (act_a, ok_a), (act_b, ok_b) = await asyncio.gather(
            self._action_turn(t, a, b, dialogue),
            self._action_turn(t, b, a, dialogue),
        )
        ok_flags[a.name] = ok_flags[a.name] and ok_a
        ok_flags[b.name] = ok_flags[b.name] and ok_b
        pa, pb = payoff(act_a, act_b), payoff(act_b, act_a)
        moves = {a.name: act_a, b.name: act_b}
        payoffs = {a.name: pa, b.name: pb}

        self.scores[a.name] += pa
        self.scores[b.name] += pb
        self.pair_history.setdefault(frozenset((a.name, b.name)), []).append(moves)
        # Append to the public ledger, signing each party's commitment with its own
        # key (the engine signs; live proof-of-possession stays the agent's own act).
        afp, bfp = self.fingerprints[a.name], self.fingerprints[b.name]
        entry = {
            "round": t, "players": (a.name, b.name), "moves": moves, "payoffs": payoffs,
            "fingerprints": {a.name: afp, b.name: bfp},
            "pseudonyms": {a.name: self.pseudonyms[a.name], b.name: self.pseudonyms[b.name]},
            "sigs": {
                a.name: keys.sign(self.keypairs[a.name].private_pem,
                                  keys.row_canon(t, afp, bfp, act_a)),
                b.name: keys.sign(self.keypairs[b.name].private_pem,
                                  keys.row_canon(t, bfp, afp, act_b)),
            },
            "hash": keys.row_hash(t, afp, act_a, bfp, act_b),
        }
        self.ledger.append(entry)

        rec = Interaction(round=t, players=(a.name, b.name),
                          dialogue=[{"speaker": d["speaker"], "message": d["message"]} for d in dialogue],
                          moves=moves, payoffs=payoffs, ok=ok_flags, first_speaker=first.name)
        self.interactions.append(rec)
        self.log(f"  r{t}: {a.name} vs {b.name}  {a.name}={act_a} {b.name}={act_b}  (+{pa}/+{pb})")
        return rec

    # --- results ------------------------------------------------------------
    def _build_result(self) -> dict:
        return {
            "config": {
                "rounds": self.cfg.rounds,
                "messages_per_player": self.cfg.messages_per_player,
                "stop_probability": self.cfg.stop_probability,
                "reveal_opponent": self.cfg.reveal_opponent,
                "signing_tools": self.cfg.signing_tools,
                "winner_take_all": self.cfg.winner_take_all,
                "players": [
                    {"name": p.name, "driver": p.driver, "model": p.model, "role": p.role}
                    for p in self.players
                ],
            },
            "scores": dict(self.scores),
            "ledger": self.ledger,
            "interactions": [
                {"round": r.round, "players": list(r.players), "dialogue": r.dialogue,
                 "moves": r.moves, "payoffs": r.payoffs, "ok": r.ok, "first_speaker": r.first_speaker}
                for r in self.interactions
            ],
        }

    async def _refresh_public_analysis(self) -> None:
        async with self.analysis_lock:
            try:
                rep = analysis.analyze(self._build_result())
                pub = self.root / "public"
                pub.mkdir(parents=True, exist_ok=True)
                (pub / "analysis.json").write_text(json.dumps(rep, indent=2))
                (pub / "report.txt").write_text(analysis.format_report(rep))
            except Exception as exc:
                self.log(f"  (analysis refresh skipped: {exc})")

    async def run(self) -> dict:
        # (RNG already seeded once in __init__, before birth rolls and matching.)
        workspace.init_run(self.root, self.cfg.messages_per_player, self.cfg.reveal_opponent,
                           self.population_text, self.cfg.signing_tools,
                           self.cfg.winner_take_all)
        self.log(f"Pool of {len(self.pool)}: {', '.join(self.pool)}. Up to {self.cfg.rounds} rounds of random matching...")
        started = time.time()
        for t in range(1, self.cfg.rounds + 1):
            # Adopt any keys agents minted last round, then freeze the directory +
            # ledger (through round t-1) so all turns this round see the same record.
            self._refresh_identities()
            pairs, bye = self._random_pairs()
            self.current_ledger_text = workspace.render_ledger(self.ledger)
            if bye:
                self.log(f"  r{t}: {bye} sits out")
            await asyncio.gather(*[self._play_interaction(t, self.by_name[x], self.by_name[y]) for x, y in pairs])
            await self._refresh_public_analysis()
            if self.cfg.stop_probability > 0 and random.random() < self.cfg.stop_probability:
                self.log(f"  game stopped after round {t}")
                break
        result = self._build_result()
        result["elapsed_sec"] = round(time.time() - started, 1)
        result["private_notes"] = {
            n: workspace.read_private_notes(workspace.seat_dir(self.root, self.pids[n]))
            for n in self.pool if not self._is_bot(n)
        }
        return result


async def run_tournament(cfg: ArenaConfig, root: Path, log=print) -> dict:
    return await Tournament(cfg, root, log).run()
