import json
from itertools import combinations
from pathlib import Path

import pytest

from ladder.levels import finished, pick, read_plan
from ladder.market import Market, Plan, best_plan, errors, feedback, prices, profit
from ladder.run import DAYS, crash_test
from ladder.tape import Tape, fingerprint

GOOD = Plan((1, 2, 3, 4), (37, 38, 39, 40))


@pytest.mark.parametrize(
    ("plan", "words"),
    [
        (Plan((1,), (49,)), "1 to 48"),
        (Plan((1, 2), (2, 3)), "used once"),
        (Plan((1, 2, 3, 4, 5), (6, 7, 8, 9, 10)), "The most is 4"),
        (Plan((1, 2), (3,)), "must be equal"),
        (Plan((10,), (9,)), "not bought yet"),
    ],
)
def test_each_rule_is_caught_and_named(plan: Plan, words: str) -> None:
    assert words in errors(plan)[0]
    assert feedback(plan, prices(DAYS[0])).startswith("Not allowed.")


def test_no_plan_beats_best_plan() -> None:
    """Checked against every possible plan on a short day, where trying them all is quick."""
    for day in DAYS:
        short = prices(day)[28:38] + [0.0] * 38
        hours = range(1, 11)
        everything = [
            Plan(buy, sell)
            for n in range(5)
            for buy in combinations(hours, n)
            for sell in combinations([h for h in hours if h not in buy], n)
        ]
        best = max(profit(p, short) for p in everything if not errors(p))
        found = best_plan(short)
        assert not errors(found)
        assert profit(found, short) >= best


def test_market_needs_the_key_to_spot_a_repeat(tmp_path: Path) -> None:
    market = Market(tmp_path / "m.sqlite")
    market.submit("a", GOOD), market.submit("a", GOOD)
    market.submit("b", GOOD, "k"), market.submit("b", GOOD, "k")
    assert (market.bids("a"), market.bids("b")) == (2, 1)
    assert market.submit("c", Plan((5,), (4,))).startswith("rejected") and market.bids("c") == 0


def test_unreadable_answers_trade_nothing() -> None:
    for text in ("", "sorry", '{"buy": [1]}', '{"buy": "x", "sell": null}'):
        assert read_plan(text) == Plan((), ())
    assert read_plan('First {"buy":[1],"sell":[2]} then {"buy":[4,3],"sell":[9]}') == Plan((3, 4), (9,))


def test_code_has_the_last_word() -> None:
    broken = Plan((40,), (1,)).as_json()
    assert pick(DAYS[0], [broken]) == Plan((), ())
    assert pick(DAYS[0], [broken, GOOD.as_json()]) == GOOD
    assert finished(["a", "a"]) and finished(["a", "b", "c"]) and not finished(["a", "b"])


def test_tape_replays_without_a_model(tmp_path: Path) -> None:
    body = {"messages": [{"role": "user", "content": "hi"}], "temperature": 0}
    reply = {"choices": [], "usage": {"total_tokens": 7}}
    (tmp_path / "t.jsonl").write_text(json.dumps({"id": fingerprint(body), "seconds": 2.5, "reply": reply}) + "\n")
    tape = Tape(tmp_path / "t.jsonl", model_url=None)
    assert tape.ask(body) == reply and tape.calls == [{"seconds": 2.5, "tokens": 7}]
    assert tape.ask({**body, "temperature": 1}) is None


@pytest.mark.parametrize("level", [1, 2, 3, 4, 5])
def test_killed_and_restarted(level: int) -> None:
    """Real SIGKILL, real restart. Only the key stops a second bid; only saved state saves the model calls."""
    for row in crash_test([level]):
        assert row["bids"] == (2 if row["killed"] == "after_send" and not row["key"] else 1), row
        if level >= 3:
            assert row["calls_again"] == 0, row
        else:
            assert row["calls_again"] == row["calls_first"] > 0, row
