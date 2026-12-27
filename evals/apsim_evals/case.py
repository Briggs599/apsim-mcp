"""One eval, and the registry they live in."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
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
}

SETS = ("regression", "hillclimb", "frontier")

Outcome = tuple[str, bool, str]  # check name, passed, detail
Solve = Callable[[Tools], Awaitable[dict[str, Any]]]
Setup = Callable[[Tools], Awaitable[None]]
Verify = Callable[[Tools, dict[str, Any]], Awaitable[list[Outcome]]]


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
    facts: Solve | None = None    # works out values the question quotes, such as {yields}

    def prompt(self) -> str:
        keys = "\n".join(f'- "{k}": {f.about}' for k, f in self.fields.items())
        limit = (f"\n\nRunning the model is slow and I'm paying for it, so you may simulate at most "
                 f"{self.max_sims} treatments in total. A plain run counts as one, and a factorial "
                 "counts as one for each combination. A run that fails still counts. Going over the "
                 "limit fails the job."
                 if self.max_sims else "")
        return f"{self.question.strip()}{limit}\n\nReport these keys:\n{keys}"

    async def ask(self, tools: Any) -> str:
        """The prompt with the question's ``facts`` filled in, worked out on the same engine."""
        text = self.prompt()
        for name, value in (await self.facts(tools) if self.facts else {}).items():
            text = text.replace("{" + name + "}", str(value))
        return text


CASES: dict[str, Case] = {}
WRONG: dict[str, Solve] = {}  # one solution per eval that falls into its trap


def case(id: str, category: str, *, question: str, trap: str, fields: dict[str, Field],
         needs_tool: str = "run_model", setup: Setup | None = None,
         verify: Verify | None = None, set: str = "regression",
         budget: int | None = None, max_sims: int | None = None,
         facts: Solve | None = None) -> Callable[[Solve], Solve]:
    """Register an eval. The decorated function is its reference solution."""
    if category not in CATEGORIES or set not in SETS:
        raise ValueError(f"unknown category or set: {category!r}, {set!r}")

    def register(solve: Solve) -> Solve:
        if id in CASES:
            raise ValueError(f"two evals share the id {id!r}")
        CASES[id] = Case(id, category, question, trap, fields, solve, needs_tool, setup, verify, set,
                         budget, max_sims, facts)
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
