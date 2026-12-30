"""Gate rules. All business logic lives here; storage and HTTP stay out."""

import hashlib
import json
import logging
import random
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import RLock
from typing import Any

from .attention import Attention, assess
from .config import PlantedTest, Policy
from .store import Action, Decision, Event, Store

LOG_PREFIX = "[GateService]"


class GateError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Outcome:
    status: str
    was_test: bool = False
    caught: bool = False
    why: str = ""
    pulled_back: int = 0
    wrong: str = ""


@dataclass(frozen=True)
class View:
    attention: Attention
    tests: list[bool]
    pace: list[Decision]
    fast_seconds: float
    queue: list[Action]
    events: list[Event]
    suggestions: list[tuple[str, int]]


def hash_args(tool: str, args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True).encode()).hexdigest()


class GateService:
    def __init__(
        self,
        store: Store,
        policy: Policy,
        logger: logging.Logger,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.time,
        solo: bool = False,
    ) -> None:
        self._store, self._policy, self._log = store, policy, logger
        self._rng = rng or random.SystemRandom()
        self._clock = clock
        self._solo = solo  # one approver only: a slipping yes means "read it again", not "ask someone else"
        self._lock = RLock()
        self._next_test = self._draw_gap()
        self.version = 0  # bumps on every write; the live stream watches it

    @contextmanager
    def _write(self) -> Iterator[None]:
        with self._lock:
            try:
                yield
                self._store.commit()
                self.version += 1
            except BaseException:
                self._store.rollback()
                raise

    # ---- agent side ----

    def submit(self, agent: str, tool: str, args: dict[str, Any], reason: str) -> Action:
        self._log.debug("%s submit agent=%s tool=%s", LOG_PREFIX, agent, tool)
        with self._write():
            risk = self._policy.risk_of(tool)
            if risk == "medium" and self._store.is_auto_allowed(tool):
                risk = "low"
            status = {"low": "allowed", "blocked": "blocked"}.get(risk, "pending")
            if status == "pending" and self._store.pending_count(agent) >= self._policy.max_pending:
                raise GateError(429, "Too many requests waiting for approval")
            action = self._new_action(agent, tool, args, reason, risk, status, None)
            self._event({"allowed": "auto_allowed"}.get(status, status), agent, tool, reason)
            if status == "pending" and self._store.held_since_test() >= self._next_test:
                self._plant_test(agent)
            return action

    def get(self, action_id: str) -> Action:
        self._log.debug("%s get id=%s", LOG_PREFIX, action_id)
        with self._lock:
            action = self._store.action(action_id)
        if action is None or action.is_test:  # an agent must not learn that tests exist
            raise GateError(404, "Unknown action")
        return action

    def claim(self, action_id: str) -> Action:
        """Hand over an approved action exactly once. The agent runs these args and no others."""
        self._log.debug("%s claim id=%s", LOG_PREFIX, action_id)
        with self._write():
            action = self.get(action_id)
            if not self._store.move(action_id, "allowed", "claimed"):
                raise GateError(409, f"Action is {action.status}, not allowed")
            self._event("claimed", action.agent, action.tool, "")
            return action

    def withdraw(self, action_id: str) -> None:
        """The agent no longer wants this. Safe to call twice; never undoes a claim."""
        self._log.debug("%s withdraw id=%s", LOG_PREFIX, action_id)
        with self._write():
            action = self.get(action_id)
            if action.status in ("pending", "needs_second", "allowed"):
                self._store.move(action_id, action.status, "withdrawn")
                self._event("withdrawn", action.agent, action.tool, "")

    # ---- reviewer side ----

    def decide(self, reviewer: str, action_id: str, approved: bool, args_hash: str) -> Outcome:
        self._log.debug("%s decide reviewer=%s id=%s", LOG_PREFIX, reviewer, action_id)
        with self._write():
            action = next((a for a in self._store.waiting_for(reviewer) if a.id == action_id), None)
            if action is None:
                raise GateError(409, "Already decided")
            if action.args_hash != args_hash:
                raise GateError(409, "The request changed since it was shown")
            now = self._clock()
            before = self._attention(reviewer)
            started = max(action.created, self._store.last_decision_at(reviewer))
            self._store.add_decision(action_id, reviewer, approved, max(0.0, now - started), now)

            if action.is_test:
                return self._settle_test(reviewer, action, approved)
            if not approved:
                self._store.move(action_id, action.status, "denied")
                self._event("denied", reviewer, action.tool, "")
                return Outcome("denied")

            slipping = "slipping" in (before.state, self._attention(reviewer).state)
            if action.risk == "high" and slipping:
                # A slipping approver can say no, or be the first yes. Never the last.
                status = self._ask_again(action, action.status)
                self._event(status, reviewer, action.tool, "Approver is slipping")
                return Outcome(status)
            self._store.move(action_id, action.status, "allowed")
            self._event("approved", reviewer, action.tool, "")
            return Outcome("allowed")

    def accept_suggestion(self, reviewer: str, tool: str) -> None:
        self._log.debug("%s accept_suggestion reviewer=%s tool=%s", LOG_PREFIX, reviewer, tool)
        with self._write():
            if self._attention(reviewer).state != "alert":
                raise GateError(403, "Catch a planted test first")
            if tool not in [t for t, _ in self._store.always_approved(self._policy.attention.suggest_after)]:
                raise GateError(409, "Not a current suggestion")
            self._store.auto_allow(tool, reviewer, self._clock())
            self._event("rule_added", reviewer, tool, "Now runs without asking")

    def view(self, reviewer: str) -> View:
        with self._lock:
            return View(
                self._attention(reviewer),
                self._store.tests(reviewer)[-12:],
                self._store.history(reviewer, 24),
                self._policy.attention.fast_seconds,
                self._store.waiting_for(reviewer),
                self._store.events(14),
                self._store.always_approved(self._policy.attention.suggest_after),
            )

    # ---- internals ----

    def _attention(self, reviewer: str) -> Attention:
        s = self._policy.attention
        return assess(self._store.tests(reviewer), self._store.seconds(reviewer, s.fast_window), s)

    def _settle_test(self, reviewer: str, action: Action, approved: bool) -> Outcome:
        self._store.move(action.id, action.status, "test_missed" if approved else "test_caught")
        why = action.test_why or ""
        if not approved:
            self._event("test_caught", reviewer, action.tool, why)
            return Outcome("test_caught", was_test=True, caught=True, why=why, wrong=action.test_wrong)
        # They just waved through something plainly wrong, so recent solo yeses are suspect too.
        recalled = self._store.unclaimed_solo_high(reviewer)
        for a in recalled:
            self._ask_again(a, "allowed")
            self._event("pulled_back", reviewer, a.tool, "Approved by a slipping approver")
        self._event("test_missed", reviewer, action.tool, why)
        self._next_test = self._policy.attention.test_every_min
        self._log.warning("%s test missed reviewer=%s recalled=%d", LOG_PREFIX, reviewer, len(recalled))
        return Outcome("test_missed", was_test=True, why=why, pulled_back=len(recalled), wrong=action.test_wrong)

    def _ask_again(self, action: Action, old: str) -> str:
        if not self._solo:
            self._store.move(action.id, old, "needs_second")
            return "needs_second"
        self._store.requeue(action.id, old, self._clock())
        if not self._store.test_waiting() and self._rng.random() < 0.5:  # a way back, even with no new requests
            self._plant_test(action.agent)
        return "read_again"

    def _mutated(self) -> PlantedTest | None:
        """A past real request with one thing made wrong. None until there is history to use."""
        for m in self._rng.sample(self._policy.mutations, len(self._policy.mutations)):
            past = self._store.settled(m.tool)
            if not past:
                continue
            base = self._rng.choice(past)
            text = base.args.get(m.field)
            if not isinstance(text, str):
                continue
            if m.swap:
                mine = str(base.args.get(m.swap) or "")
                others = sorted({str(a.args.get(m.swap) or "") for a in past} - {mine, ""})
                wrong = self._rng.choice(others) if mine and others else ""
                changed = text.replace(mine, wrong) if wrong else text
            else:
                wrong = m.replace
                changed = re.sub(m.pattern, lambda _: m.replace, text, count=1)
            if changed != text:
                return PlantedTest(tool=base.tool, args={**base.args, m.field: changed}, reason=base.reason, why=m.why, wrong=wrong)
        return None

    def _plant_test(self, agent: str) -> None:
        t = self._mutated() or self._rng.choice(self._policy.tests)
        self._new_action(agent, t.tool, t.args, t.reason, self._policy.risk_of(t.tool), "pending", t.why, t.wrong)
        self._next_test = self._draw_gap()

    def _draw_gap(self) -> int:
        a = self._policy.attention
        return self._rng.randint(a.test_every_min, a.test_every_max)

    def _new_action(
        self, agent: str, tool: str, args: dict[str, Any], reason: str, risk: str, status: str,
        why: str | None, wrong: str = "",
    ) -> Action:
        action = Action(
            uuid.uuid4().hex, agent, tool, args, hash_args(tool, args), reason, risk, status, why, self._clock(), wrong
        )
        self._store.add_action(action)
        return action

    def _event(self, kind: str, actor: str, tool: str, detail: str) -> None:
        self._store.add_event(self._clock(), kind, actor, tool, detail)
