import logging
import random
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from attention_gate.app import create_app, for_reviewer, parse_reviewers
from attention_gate.attention import assess
from attention_gate.config import load_policy
from attention_gate.service import GateError, GateService
from attention_gate.store import Action, Store

POLICY = load_policy(Path(__file__).parent.parent / "policy.toml")
S = POLICY.attention


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def gate(clock: Clock) -> GateService:
    return GateService(Store(":memory:"), POLICY, logging.getLogger("t"), random.Random(1), clock)


def decide(gate: GateService, clock: Clock, who: str, a: Action, ok: bool, secs: float = 10) -> Any:
    clock.now += secs
    return gate.decide(who, a.id, ok, a.args_hash)


def next_test(gate: GateService, clock: Clock, who: str = "siva") -> Action:
    """Work the queue properly until a planted test turns up."""
    for _ in range(S.test_every_max + 1):
        gate.submit("bot", "update_ticket", {}, "")
        for a in gate.view(who).queue:
            if a.is_test:
                return a
            if a.status == "pending":
                decide(gate, clock, who, a, True)
    raise AssertionError("no test planted")


def test_risk_routes(gate: GateService) -> None:
    assert gate.submit("bot", "read_x", {}, "").status == "allowed"
    assert gate.submit("bot", "drop_table", {}, "").status == "blocked"
    assert gate.submit("bot", "never_heard_of_it", {}, "").risk == "high"


def test_claim_works_once_and_only_after_approval(gate: GateService, clock: Clock) -> None:
    a = gate.submit("bot", "send_payment", {"amount": 5}, "")
    with pytest.raises(GateError):
        gate.claim(a.id)
    decide(gate, clock, "siva", a, True)
    assert gate.claim(a.id).args == {"amount": 5}
    with pytest.raises(GateError):
        gate.claim(a.id)


def test_decision_is_bound_to_what_was_shown(gate: GateService) -> None:
    a = gate.submit("bot", "send_payment", {"amount": 5}, "")
    with pytest.raises(GateError, match="changed"):
        gate.decide("siva", a.id, True, "other-hash")


def test_planted_test_is_invisible_to_agent_and_never_claimable(gate: GateService, clock: Clock) -> None:
    t = next_test(gate, clock)
    for call in (gate.get, gate.claim):
        with pytest.raises(GateError, match="Unknown"):
            call(t.id)
    decide(gate, clock, "siva", t, True)
    with pytest.raises(GateError, match="Unknown"):
        gate.claim(t.id)


def test_reviewer_payload_does_not_leak_the_test(gate: GateService, clock: Clock) -> None:
    t = next_test(gate, clock)
    real = gate.submit("bot", "send_email", {}, "")
    assert for_reviewer(t).keys() == for_reviewer(real).keys()
    assert t.test_why not in str(for_reviewer(t))
    assert for_reviewer(t)["created"] % 60 == 0
    assert "pending" not in [e.kind for e in gate.view("siva").events]  # no tell in the activity feed


def test_miss_pulls_back_unclaimed_high_risk_and_needs_second_person(gate: GateService, clock: Clock) -> None:
    ran = gate.submit("bot", "send_payment", {"n": 1}, "")
    waiting = gate.submit("bot", "send_payment", {"n": 2}, "")
    decide(gate, clock, "siva", ran, True)
    gate.claim(ran.id)
    decide(gate, clock, "siva", waiting, True)
    out = decide(gate, clock, "siva", next_test(gate, clock), True)
    assert (out.was_test, out.caught, out.pulled_back) == (True, False, 1)
    assert gate.get(waiting.id).status == "needs_second"
    assert gate.get(ran.id).status == "claimed"
    with pytest.raises(GateError):  # same person cannot be both approvers
        gate.decide("siva", waiting.id, True, waiting.args_hash)
    assert decide(gate, clock, "asha", waiting, True).status == "allowed"


def test_two_slipping_people_cannot_clear_high_risk(gate: GateService, clock: Clock) -> None:
    for who in ("siva", "asha"):
        decide(gate, clock, who, next_test(gate, clock, who), True)
    a = gate.submit("bot", "send_payment", {}, "")
    assert decide(gate, clock, "siva", a, True).status == "needs_second"
    assert decide(gate, clock, "asha", a, True).status == "needs_second"


def test_catching_tests_restores_trust(gate: GateService, clock: Clock) -> None:
    decide(gate, clock, "siva", next_test(gate, clock), True)
    assert gate.view("siva").attention.state == "slipping"
    for _ in range(S.recover_after):
        decide(gate, clock, "siva", next_test(gate, clock), False)
    assert gate.view("siva").attention.state == "alert"


def test_speed_alone_counts_as_slipping() -> None:
    assert assess([True], [0.5] * S.fast_window, S).state == "slipping"
    assert assess([True], [0.5] * (S.fast_window - 1), S).state == "alert"
    assert assess([], [], S).state == "unproven"
    assert assess([False, True], [9.0], S).state == "slipping"
    assert assess([False, True, True], [9.0], S).state == "alert"


def test_suggestion_needs_alert_reviewer_and_never_covers_high_risk(gate: GateService, clock: Clock) -> None:
    with pytest.raises(GateError):
        gate.accept_suggestion("siva", "update_ticket")
    while not any(t == "update_ticket" for t, _ in gate.view("siva").suggestions):
        decide(gate, clock, "siva", next_test(gate, clock), False)
    gate.accept_suggestion("siva", "update_ticket")
    assert gate.submit("bot", "update_ticket", {}, "").status == "allowed"
    with pytest.raises(GateError):
        gate.accept_suggestion("siva", "send_payment")


def test_flooding_is_capped(gate: GateService) -> None:
    for _ in range(POLICY.max_pending):
        gate.submit("bot", "send_email", {}, "")
    with pytest.raises(GateError, match="Too many"):
        gate.submit("bot", "send_email", {}, "")
    gate.submit("other", "send_email", {}, "")


def test_http_auth(gate: GateService) -> None:
    http = TestClient(create_app(gate, "agent-t", {"siva": "rev-t"}, logging.getLogger("t")))
    body = {"agent": "bot", "tool": "send_email", "args": {}}
    assert http.post("/v1/actions", json=body).status_code == 401
    assert http.post("/v1/actions", json=body, headers={"authorization": "Bearer rev-t"}).status_code == 401
    a = http.post("/v1/actions", json=body, headers={"authorization": "Bearer agent-t"}).json()
    vote = {"approve": True, "args_hash": "x"}
    url = f"/v1/actions/{a['id']}/decision"
    assert http.post(url, json=vote, headers={"authorization": "Bearer agent-t"}).status_code == 401
    assert http.post(url, json=vote, headers={"authorization": "Bearer rev-t"}).status_code == 409


def test_shared_tokens_are_refused() -> None:
    with pytest.raises(ValueError):
        parse_reviewers("a:same,b:same")
    with pytest.raises(ValueError):
        parse_reviewers("")


OUTREACH = load_policy(Path(__file__).parent.parent / "policies" / "outreach.toml")


def email(n: int) -> dict[str, Any]:
    biz = f"Firm {n} Ltd"
    return {"to": f"hi@firm{n}.example", "business": biz, "subject": "Hello", "message": f"Hi Sam,\n\nAbout {biz}."}


@pytest.fixture
def solo(clock: Clock) -> GateService:
    return GateService(Store(":memory:"), OUTREACH, logging.getLogger("t"), random.Random(3), clock, solo=True)


def test_solo_slipping_yes_is_asked_again_and_he_can_recover(solo: GateService, clock: Clock) -> None:
    n = 0
    while not any(a.is_test for a in solo.view("siva").queue):
        n += 1
        solo.submit("outreach", "send_outreach_email", email(n), "")
    for a in solo.view("siva").queue:
        decide(solo, clock, "siva", a, True)  # waves everything through, test included
    assert solo.view("siva").attention.state == "slipping"
    assert len([a for a in solo.view("siva").queue if not a.is_test]) == n  # every unsent yes came back
    for _ in range(400):  # no new requests: reading properly must still get him out
        queue = solo.view("siva").queue
        if not queue:
            break
        decide(solo, clock, "siva", queue[0], not queue[0].is_test)
    assert solo.view("siva").attention.state == "alert"
    assert solo.view("siva").queue == []


def test_tests_are_broken_copies_of_past_requests(solo: GateService, clock: Clock) -> None:
    found: set[str] = set()
    for n in range(1, 200):
        solo.submit("outreach", "send_outreach_email", email(n), "")
        for a in solo.view("siva").queue:
            if a.is_test and a.args["business"].startswith("Firm"):
                real = email(int(a.args["business"].split()[1]))
                assert sum(a.args[k] != real[k] for k in real) == 1  # exactly one thing is wrong
                assert a.test_wrong and any(a.test_wrong in str(v) for v in a.args.values())
                assert "test_wrong" not in for_reviewer(a)
                found.add(a.test_why or "")
            decide(solo, clock, "siva", a, not a.is_test)
    assert found == {m.why for m in OUTREACH.mutations}


def test_withdraw_removes_it_but_never_undoes_a_claim(gate: GateService, clock: Clock) -> None:
    a, b = (gate.submit("bot", "send_email", {"n": n}, "") for n in (1, 2))
    gate.withdraw(a.id)
    assert a.id not in [q.id for q in gate.view("siva").queue]
    decide(gate, clock, "siva", b, True)
    gate.claim(b.id)
    gate.withdraw(b.id)
    assert gate.get(b.id).status == "claimed"


def test_database_from_an_older_version_still_opens(tmp_path: Path) -> None:
    import sqlite3

    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE actions (id TEXT PRIMARY KEY, agent TEXT, tool TEXT, args TEXT, args_hash TEXT, reason TEXT, "
               "risk TEXT, status TEXT, test_why TEXT, created REAL)")
    db.execute("INSERT INTO actions VALUES ('a','bot','x','{}','h','','high','pending',NULL,1)")
    db.commit()
    db.close()
    assert [a.id for a in Store(path).waiting_for("siva")] == ["a"]
