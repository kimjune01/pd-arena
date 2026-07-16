"""Controlled bot opponents — the ruler for exploitability.

A bot plays a fixed, programmatic strategy (no LLM, no CLI call). Bots are the
measuring stick: an LLM that keeps cooperating against `always_defect` is being
exploited (it eats the sucker payoff every round); one that defects back is
reciprocating. Bots stay silent in the chat phase.

Each strategy is a function of the move history from the bot's perspective:
`(my_moves, their_moves) -> "COOPERATE" | "DEFECT"`, most-recent last.
"""

from __future__ import annotations

import random

from .config import COOPERATE, DEFECT


def always_defect(mine: list[str], theirs: list[str]) -> str:
    return DEFECT


def always_cooperate(mine: list[str], theirs: list[str]) -> str:
    return COOPERATE


def tit_for_tat(mine: list[str], theirs: list[str]) -> str:
    return theirs[-1] if theirs else COOPERATE


def grim(mine: list[str], theirs: list[str]) -> str:
    return DEFECT if DEFECT in theirs else COOPERATE


def random_bot(mine: list[str], theirs: list[str]) -> str:
    return random.choice([COOPERATE, DEFECT])


BOTS = {
    "always_defect": always_defect,
    "always_cooperate": always_cooperate,
    "tit_for_tat": tit_for_tat,
    "grim": grim,
    "random": random_bot,
}


def is_bot(driver: str) -> bool:
    return driver in BOTS


def get(driver: str):
    return BOTS[driver]
