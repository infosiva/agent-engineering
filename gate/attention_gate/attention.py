"""Is this approver still reading? Pure functions, so the rule is easy to test and explain."""

from dataclasses import dataclass
from statistics import median
from typing import Literal

from .config import AttentionSettings

State = Literal["unproven", "alert", "slipping"]


@dataclass(frozen=True)
class Attention:
    state: State
    tests_seen: int
    tests_caught: int
    median_seconds: float | None
    cause: str


def assess(tests: list[bool], seconds: list[float], s: AttentionSettings) -> Attention:
    """tests: caught or missed, oldest first. seconds: recent decision times, oldest first."""
    recent = seconds[-s.fast_window :]
    mid = median(recent) if recent else None
    clean_run = 0
    for caught in reversed(tests):
        if not caught:
            break
        clean_run += 1

    state: State
    if clean_run < min(len(tests), s.recover_after):  # there is a miss, not yet made up for
        left = s.recover_after - clean_run
        state, cause = "slipping", f"Missed a planted test. {left} more to catch."
    elif mid is not None and len(recent) >= s.fast_window and mid < s.fast_seconds:
        state, cause = "slipping", f"Deciding in about {mid:.1f}s, too fast to be reading."
    elif not tests:
        state, cause = "unproven", "No planted test seen yet."
    else:
        state, cause = "alert", "Catching planted tests."
    return Attention(state, len(tests), sum(tests), mid, cause)
