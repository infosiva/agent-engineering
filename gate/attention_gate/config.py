"""Policy file loading. Pure data, no I/O beyond reading the file once."""

import re
import tomllib
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Risk = Literal["low", "medium", "high", "blocked"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rule(Strict):
    match: str
    risk: Risk


class AttentionSettings(Strict):
    test_every_min: int = Field(ge=1)
    test_every_max: int = Field(ge=1)
    recover_after: int = Field(ge=1)
    fast_seconds: float = Field(ge=0)
    fast_window: int = Field(ge=2)
    suggest_after: int = Field(ge=2)

    @model_validator(mode="after")
    def _ordered(self) -> "AttentionSettings":
        if self.test_every_min > self.test_every_max:
            raise ValueError("test_every_min must not exceed test_every_max")
        return self


class PlantedTest(Strict):
    tool: str
    args: dict[str, Any]
    reason: str
    why: str
    wrong: str = ""  # the exact words that are wrong, highlighted once the test is over


class Mutation(Strict):
    """Turns a past real request into a planted test, so approvers cannot learn a fixed list."""

    tool: str
    field: str
    why: str
    pattern: str = ""  # regex to replace ...
    replace: str = ""  # ... with this text
    swap: str = ""  # or: swap this argument's value for another request's, inside `field`

    @model_validator(mode="after")
    def _one_kind(self) -> "Mutation":
        if bool(self.pattern) == bool(self.swap):
            raise ValueError("a mutation needs either pattern or swap")
        re.compile(self.pattern)
        return self


class Policy(Strict):
    default: Risk
    max_pending: int = Field(ge=1)
    rules: list[Rule]
    attention: AttentionSettings
    tests: list[PlantedTest] = Field(min_length=1)
    mutations: list[Mutation] = []

    def risk_of(self, tool: str) -> Risk:
        return next((r.risk for r in self.rules if fnmatchcase(tool, r.match)), self.default)


def load_policy(path: Path) -> Policy:
    return Policy.model_validate(tomllib.loads(path.read_text()))
