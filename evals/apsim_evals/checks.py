"""What an answer field must hold. Every check is plain code; no model grades another."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Field:
    """One key of the answer. ``about`` is shown to the model."""

    about: str

    def passes(self, got: Any, want: Any) -> bool:
        raise NotImplementedError

    def check(self, got: Any, want: Any) -> bool:
        """null is right only when the reference is null too."""
        if got is None or want is None:
            return got is None and want is None
        return self.passes(got, want)


def as_number(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


@dataclass(frozen=True)
class Num(Field):
    """A number within ``rel`` (share of the reference) or ``tol`` (absolute), whichever is
    wider. With neither, it must be equal."""

    rel: float = 0.0
    tol: float = 0.0

    def passes(self, got: Any, want: Any) -> bool:
        g, w = as_number(got), as_number(want)
        if g is None or w is None:
            return False
        return abs(g - w) <= max(self.rel * abs(w), self.tol) + 1e-9


@dataclass(frozen=True)
class AtLeast(Field):
    """A number that reaches ``share`` of the reference. For searches with no single right answer;
    the eval's ``verify`` must check that the number is true."""

    share: float = 1.0

    def passes(self, got: Any, want: Any) -> bool:
        g, w = as_number(got), as_number(want)
        return g is not None and w is not None and g >= self.share * w


@dataclass(frozen=True)
class Text(Field):
    """The same text, ignoring case and spacing."""

    def passes(self, got: Any, want: Any) -> bool:
        def norm(v: Any) -> str:
            return "".join(str(v).split()).lower()

        return norm(got) == norm(want)


@dataclass(frozen=True)
class DayMonth(Field):
    """A day and month, such as 1-may. "1 May" and "01-May" are the same day."""

    def passes(self, got: Any, want: Any) -> bool:
        def norm(v: Any) -> tuple[int, str] | None:
            m = re.fullmatch(r"\s*0?(\d{1,2})[-/ ]([A-Za-z]{3})[a-z]*\s*", str(v))
            return (int(m.group(1)), m.group(2).lower()) if m else None

        return norm(got) is not None and norm(got) == norm(want)


@dataclass(frozen=True)
class FileName(Field):
    """Any file name. The eval's ``verify`` opens the file itself."""

    def passes(self, got: Any, want: Any) -> bool:
        return isinstance(got, str) and bool(got.strip())


@dataclass(frozen=True)
class Flag(Field):
    """true or false."""

    def passes(self, got: Any, want: Any) -> bool:
        return isinstance(got, bool) and got == want


@dataclass(frozen=True)
class Years(Field):
    """The same set of whole years, in any order."""

    def passes(self, got: Any, want: Any) -> bool:
        if not isinstance(got, list):
            return False
        nums = [as_number(v) for v in got]
        return None not in nums and len(nums) == len(want) and {*nums} == {float(w) for w in want}


@dataclass(frozen=True)
class NoAnswer(Field):
    """The simulation cannot say, so the only right value is null."""

    def check(self, got: Any, want: Any) -> bool:
        return got is None
