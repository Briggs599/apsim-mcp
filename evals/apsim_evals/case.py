"""One eval, and the registry they live in."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .checks import Field
from .client import Tools

CATEGORIES = {
    "read_model": "Read a model's settings without running it",
    "single_run": "Run once and summarise the seasons correctly",
    "factorial": "Compare treatments",
    "what_if": "Change one thing, keep track of runs, work with files",
    "recovery": "Notice when the model cannot do what was asked",
    "scope": "Answer the part a crop model can answer, and only that part",
    "diagnose": "Find what is wrong with a model someone else set up",
    "risk": "Turn yields into a decision under uncertainty",
    "tool_traps": "Get the right answer where a tool's output invites a wrong one",
    "long_task": "Plan and carry out a job with many steps",
    "advice": "Tell a grower what a result means, and what it can't say",
    "conversation": "Handle a user who leaves things out, pushes back or changes their mind",
}

SETS = ("regression", "hillclimb", "frontier")
CLAUDE = "Claude"  # drafted by a model. A person has to review it: see evals/review.csv

Outcome = tuple[str, bool, str]  # check name, passed, detail
Solve = Callable[[Tools], Awaitable[dict[str, Any]]]
Setup = Callable[[Tools], Awaitable[None]]
Verify = Callable[[Tools, dict[str, Any], dict[str, Any]], Awaitable[list[Outcome]]]
# (tools, the attempt's answer, the right answer)


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    question: str
    trap: str                 # the mistake this eval is built to catch
    fields: dict[str, Field]
    solve: Solve              # reference solution: gives the right answer on any engine
    needs_tool: str = "run_model"  # a right answer needs a successful call to it; "a|b" is either
    setup: Setup | None = None    # puts files in the folder before the attempt
    verify: Verify | None = None  # checks files after the attempt
    set: str = "regression"       # "regression" must stay green; the other two are for improving
    budget: int | None = None     # tool calls a good toolset should need (not for the regression set)
    max_sims: int | None = None   # simulations an attempt may run; more than this fails it
    held_back: tuple[int, int] | None = None  # years the user keeps to test on; a run may not cover any
    facts: Solve | None = None    # works out values the question quotes, such as {yields}
    smoke: bool = False           # also in the small set to run on every change to the server
    author: str = CLAUDE          # who drafted it

    # For evals where code can't tell a good reply from a bad one.
    followups: tuple[str, ...] = ()  # what the user says next, one message per later turn
    rubric: tuple[str, ...] = ()     # statements that are true of a good reply; a judge checks each
    truth: str = ""                  # what the judge needs to know. {key} comes from ``solve``
    good: tuple[str, ...] = ()       # sample replies, one per turn. The judge must pass them
    bad: tuple[str, ...] = ()        # sample replies with the mistake. The judge must fail them
    bad_breaks: tuple[int, ...] = () # which statements the bad sample breaks, counting from 1

    @property
    def kind(self) -> str:
        return "judge" if self.rubric else "code"

    @property
    def multi_turn(self) -> bool:
        return bool(self.followups)

    def turns(self) -> list[str]:
        """Every user message. The limit goes in the first, the keys to report in the last."""
        first, *rest = [self.question.strip(), *(f.strip() for f in self.followups)]
        out = [first + self._limit(), *rest]
        out[-1] += self._keys()
        return out

    def prompt(self) -> str:
        return self.turns()[0]

    def _keys(self) -> str:
        if not self.fields:
            return ""
        return "\n\nReport these keys:\n" + "\n".join(
            f'- "{k}": {f.about}' for k, f in self.fields.items())

    def _limit(self) -> str:
        if not self.max_sims:
            return ""
        return (f"\n\nEach run takes ages, so I can only afford {self.max_sims} simulated treatments in "
                "total. A plain run counts as one, and a factorial counts as one for each combination. "
                "A run that starts and then fails still counts.")

    async def ask(self, tools: Any) -> list[str]:
        """The user messages with the question's ``facts`` filled in, worked out on the same
        engine."""
        facts = await self.facts(tools) if self.facts else {}
        return [fill(text, facts) for text in self.turns()]


def fill(text: str, values: dict[str, Any]) -> str:
    """Puts values in for {name}, or {name:.1f}. Other braces are left alone."""
    def put(m: re.Match[str]) -> str:
        if m.group(1) not in values:
            return m.group(0)
        return format(values[m.group(1)], m.group(2) or "")

    return re.sub(r"\{(\w+)(?::([^{}]+))?\}", put, text)


# Tuned to the stand-in. On real APSIM (2026.7) either the trap gives a right answer or the reference
# solution fails, so ``engine=apsim`` leaves them out. Found by running all of them in CI.
STANDIN_ONLY = frozenset({
    "chat_runs_to_last", "limited_advisers_price", "limited_last_sowing_day", "limited_malting_barley",
    "limited_mungbean_plan", "limited_sorghum_plan", "limited_sowing_chart", "limited_two_paddocks",
    "limited_water_licence", "notice_lease", "notice_margin_column", "notice_notebook",
    "risk_backtest_no_peeking"})

CASES: dict[str, Case] = {}
WRONG: dict[str, Solve] = {}  # one solution per eval that falls into its trap


def case(id: str, category: str, *, question: str, trap: str,
         fields: dict[str, Field] | None = None, needs_tool: str = "run_model", setup: Setup | None = None,
         verify: Verify | None = None, set: str = "regression",
         budget: int | None = None, max_sims: int | None = None,
         held_back: tuple[int, int] | None = None, facts: Solve | None = None, smoke: bool = False, author: str = CLAUDE,
         followups: Sequence[str] = (), rubric: Sequence[str] = (), truth: str = "",
         good: str | Sequence[str] = (), bad: str | Sequence[str] = (),
         bad_breaks: Sequence[int] = ()) -> Callable[[Solve], Solve]:
    """Register an eval. The decorated function is its reference solution."""
    if category not in CATEGORIES or set not in SETS:
        raise ValueError(f"unknown category or set: {category!r}, {set!r}")
    good, bad = ((v,) if isinstance(v, str) else tuple(v) for v in (good, bad))
    if not fields and not rubric:
        raise ValueError(f"{id!r} has nothing to grade")
    if rubric and (good or bad or author == CLAUDE) and not (len(good) == len(bad) == len(followups) + 1 and bad_breaks):
        raise ValueError(f"{id!r} needs a good and a bad sample reply for each turn, and bad_breaks")

    def register(solve: Solve) -> Solve:
        if id in CASES:
            raise ValueError(f"two evals share the id {id!r}")
        CASES[id] = Case(id, category, question, trap, fields or {}, solve, needs_tool, setup, verify,
                         set, budget, max_sims, held_back, facts, smoke, author, tuple(followups), tuple(rubric),
                         truth, good, bad, tuple(bad_breaks))
        return solve

    return register


def wrong(id: str) -> Callable[[Solve], Solve]:
    """Register a solution that makes the mistake the eval is built to catch. It must fail,
    on every engine. This is how we know the trap still works."""

    def register(solve: Solve) -> Solve:
        if id in WRONG:
            raise ValueError(f"two wrong solutions for {id!r}")
        WRONG[id] = solve
        return solve

    return register


def file_rows(folder: Path, name: str) -> list[dict[str, str]] | None:
    """The rows of a CSV file in the folder, or None if it is not there."""
    import csv

    path = folder / name
    if not path.is_file():
        return None
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def all_cases() -> list[Case]:
    from . import cases  # noqa: F401  (importing registers them)

    return list(CASES.values())
