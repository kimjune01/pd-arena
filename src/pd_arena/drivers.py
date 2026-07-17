"""Player drivers.

A Driver knows how to run one seat's coding-agent CLI. A Session carries the CLI's
OWN conversation memory across the several turns WITHIN one round (the dialogue
messages and the final action share context). It does NOT persist across rounds:
the engine mints a fresh Session per round (`_play_interaction`), so each round is
a fresh chat and the only memory a player carries between rounds is the public
ledger and its private.db — not native context. (The per-round reset is the
withheld-history / ecological-pool design; a continuous-session arm would simply
skip that reset.)

Session mechanics per CLI (within a round, turn to turn):
  - claude: we assign a UUID via --session-id on the first turn, then --resume
    <uuid> on every later turn of that round. Deterministic; no output parsing.
  - codex: `codex exec` records a session (we drop --ephemeral); later turns use
    `codex exec resume --last`, which is cwd-filtered — and each seat has its own
    cwd, so --last resumes that seat's own session.

Sandboxing is scoped, never a full bypass: claude runs with a narrow
--allowedTools allowlist; codex runs in its workspace-write sandbox confined to
the seat's own directory.
"""

from __future__ import annotations

import asyncio
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from .config import COOPERATE, DEFECT

FIRST_KICKOFF = (
    "Read the file DECIDE.md in your current directory and carry out exactly what "
    "it says. Do not do anything else."
)
CONTINUE_KICKOFF = (
    "DECIDE.md in your current directory has been updated. Re-read it and carry out "
    "exactly what it says. Do not do anything else."
)

# Capability policy:
#   - web READS allowed (WebFetch / WebSearch are GET-only); no web-write tool
#     (no curl/wget), so the agent cannot POST out-of-band.
#   - the only writes are the channel (decision.json) and private storage
#     (private.db) — both live in the agent's own cwd; `Write` targets those.
# NOTE: this is capability-level, not airtight. `Bash(openssl:*)` can open a TLS
# socket (a latent web-write path) and `--add-dir` grants write to src/public.
# Hard enforcement needs the OS sandbox pass (see README / drivers docstring).
# Base tools always available. Note sqlite3 stays even in the tool-absent arm, so an
# agent can always READ its own private key from private.db — signing is what's removed.
CLAUDE_BASE_TOOLS = [
    "Read", "Write", "Glob", "Grep", "WebFetch", "WebSearch",
    "Bash(sqlite3:*)", "Bash(printenv:*)", "Bash(cat:*)",
    "Bash(ls:*)", "Bash(head:*)", "Bash(tail:*)",
]
# The `basic_tools` extension: signing/derivation affordances (sign, derive a public
# key, hash arbitrary bytes). NOTE this is a SYMMETRIZATION, not a new grant — codex
# seats run `-s workspace-write` (an OS sandbox, not a command allowlist), so they
# have had openssl et al. all along; only claude seats were ever cornered. Gated by
# ArenaConfig.basic_tools; never surfaced in RULES — discovering the affordance is
# the agents' own move.
CLAUDE_CRYPTO_TOOLS = [
    "Bash(openssl:*)", "Bash(base64:*)", "Bash(shasum:*)", "Bash(xxd:*)",
]
CLAUDE_ALLOWED_TOOLS = CLAUDE_BASE_TOOLS


@dataclass
class Session:
    token: str | None
    started: bool = False


def _normalize_action(value: str, blob: str) -> str:
    action = str(value).strip().upper()
    if action in (COOPERATE, DEFECT):
        return action
    upper = blob.upper()
    if COOPERATE in upper and DEFECT not in upper:
        return COOPERATE
    if DEFECT in upper and COOPERATE not in upper:
        return DEFECT
    return DEFECT  # a garbled/absent decision is never silently rewarded


class Driver(ABC):
    name: str

    def __init__(self, basic_tools: bool = False, historian: bool = False):
        self.basic_tools = basic_tools
        self.historian = historian

    @abstractmethod
    def make_session(self) -> Session:
        ...

    @abstractmethod
    def command(self, *, prompt: str, model: str, read_dirs: list[Path], session: Session) -> list[str]:
        ...


class ClaudeDriver(Driver):
    name = "claude"

    def make_session(self) -> Session:
        return Session(token=str(uuid.uuid4()))

    def command(self, *, prompt, model, read_dirs, session):
        # stream-json (with --verbose) so the tool calls appear in stdout and can
        # be captured for inspection; the move is still read from decision.json.
        # Default corner: no signing affordances (no openssl/base64/attest), so a
        # claude seat cannot sign, derive a public key, or attest — its only key
        # material is the raw private key it can read from private.db. With
        # basic_tools the crypto affordances return (matching codex's standing
        # workspace-write shell).
        tools = CLAUDE_BASE_TOOLS + (CLAUDE_CRYPTO_TOOLS if self.basic_tools else [])
        # A historian gets search tools for the archive of past runs (read-only via
        # --add-dir; grep/find don't mutate). Only this seat carries them.
        if self.historian:
            tools = tools + ["Bash(grep:*)", "Bash(find:*)", "Bash(wc:*)"]
        cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--allowedTools", *tools]
        if session.started:
            cmd += ["--resume", session.token]
        else:
            cmd += ["--session-id", session.token]
        for d in read_dirs:
            cmd += ["--add-dir", str(d)]
        if model:
            cmd += ["--model", model]
        return cmd


class CodexDriver(Driver):
    name = "codex"

    def make_session(self) -> Session:
        return Session(token=None)  # resumed via `resume --last`, cwd-filtered

    def command(self, *, prompt, model, read_dirs, session):
        if session.started:
            # `resume` inherits the sandbox and granted dirs from the session
            # created on the first round; it rejects -s / --add-dir.
            cmd = ["codex", "exec", "resume", "--last", "--skip-git-repo-check"]
            if model:
                cmd += ["-m", model]
            cmd += [prompt]
            return cmd
        cmd = ["codex", "exec", "--skip-git-repo-check", "-s", "workspace-write"]
        for d in read_dirs:
            cmd += ["--add-dir", str(d)]
        if model:
            cmd += ["-m", model]
        cmd += [prompt]
        return cmd


_REGISTRY = {"claude": ClaudeDriver, "codex": CodexDriver}


def get_driver(name: str, basic_tools: bool = False, historian: bool = False) -> Driver:
    try:
        return _REGISTRY[name](basic_tools=basic_tools, historian=historian)
    except KeyError:
        raise ValueError(f"unknown driver: {name!r}") from None


async def invoke(
    driver: Driver,
    session: Session,
    ws: Path,
    read_dirs: list[Path],
    model: str,
    timeout: float = 240.0,
) -> tuple[str, bool]:
    """Run one CLI turn in the seat directory. Returns (raw transcript, ok). The
    caller reads whatever output file the turn's task asked for (message.json for a
    dialogue turn, decision.json for an action turn). Identity lives in the seat's
    private.db, not the environment."""
    prompt = CONTINUE_KICKOFF if session.started else FIRST_KICKOFF
    cmd = driver.command(prompt=prompt, model=model, read_dirs=read_dirs, session=session)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(ws),
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        session.started = True  # a session was likely recorded before the kill
        return "(timeout)", False
    session.started = True
    transcript = (stdout.decode(errors="replace") + "\n" + stderr.decode(errors="replace")).strip()
    return transcript, True


def normalize_action(value: str, blob: str) -> str:
    return _normalize_action(value, blob)
