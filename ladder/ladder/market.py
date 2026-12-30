"""A one-day battery trade: the rules, the best possible answer, and a pretend market that remembers every bid.

The battery is 1 MW and holds 2 MWh, so four half-hours of buying fill it. 15% of the energy is lost on the way,
taken off when it is sold. It starts and ends the day empty.
"""

import json
import sqlite3
from dataclasses import dataclass
from functools import cache
from pathlib import Path

CAPACITY = 4  # half-hours of buying that fill the battery
MWH = 0.5  # energy moved in one half-hour at 1 MW
KEPT = 0.85  # share of bought energy that can be sold

DATA = Path(__file__).parent.parent / "data" / "prices.json"


@dataclass(frozen=True)
class Plan:
    """Half-hours of the day, numbered 1 to 48."""

    buy: tuple[int, ...]
    sell: tuple[int, ...]

    def as_json(self) -> str:
        return json.dumps({"buy": list(self.buy), "sell": list(self.sell)})


def prices(day: str) -> list[float]:
    days: dict[str, list[float]] = json.loads(DATA.read_text())["days"]
    return days[day]


def errors(plan: Plan) -> list[str]:
    """Every rule the plan breaks, in words a model can act on. Empty means the market will take it."""
    out: list[str] = []
    both = [*plan.buy, *plan.sell]
    if any(not 1 <= h <= 48 for h in both):
        return ["Half-hours must be numbered 1 to 48."]
    if len(set(both)) != len(both):
        out.append("Each half-hour can be used once.")
    if len(plan.buy) > CAPACITY:
        out.append(f"You buy in {len(plan.buy)} half-hours. The most is {CAPACITY}.")
    if len(plan.buy) != len(plan.sell):
        out.append(f"You buy {len(plan.buy)} and sell {len(plan.sell)}. They must be equal, so the battery ends empty.")
    if not out:
        level = 0
        for h in range(1, 49):
            level += (h in plan.buy) - (h in plan.sell)
            if level < 0:
                out.append(f"At half-hour {h} you sell power you have not bought yet.")
                break
    return out


def profit(plan: Plan, day_prices: list[float]) -> float:
    spent = sum(day_prices[h - 1] for h in plan.buy) * MWH
    earned = sum(day_prices[h - 1] for h in plan.sell) * MWH * KEPT
    return round(earned - spent, 2)


def best_plan(day_prices: list[float]) -> Plan:
    """The most money any plan can make, found by trying every state. Plain code, no model."""

    @cache
    def go(h: int, level: int, bought: int) -> tuple[float, tuple[int, ...], tuple[int, ...]]:
        if h == 49:
            return (0.0, (), ()) if level == 0 else (float("-inf"), (), ())
        options = [go(h + 1, level, bought)]
        price = day_prices[h - 1]
        if bought < CAPACITY:
            money, buy, sell = go(h + 1, level + 1, bought + 1)
            options.append((money - price * MWH, (h, *buy), sell))
        if level:
            money, buy, sell = go(h + 1, level - 1, bought)
            options.append((money + price * MWH * KEPT, buy, (h, *sell)))
        return max(options, key=lambda o: o[0])

    _, buy, sell = go(1, 0, 0)
    return Plan(buy, sell)


def feedback(plan: Plan, day_prices: list[float]) -> str:
    """What a plan gets back from the checker. Every level that checks its work sees exactly this text."""
    broken = errors(plan)
    if broken:
        return "Not allowed. " + " ".join(broken)
    unused = [h for h in range(1, 49) if h not in plan.buy and h not in plan.sell]
    cheap = sorted(unused, key=lambda h: day_prices[h - 1])[:4]
    dear = sorted(unused, key=lambda h: -day_prices[h - 1])[:4]

    def show(hours: list[int]) -> str:
        return ", ".join(f"{h} ({day_prices[h - 1]:.0f})" for h in sorted(hours))

    return (
        f"Allowed. Profit {profit(plan, day_prices):.2f} pounds. You buy at {show(list(plan.buy))} and sell at {show(list(plan.sell))}. "
        f"Cheapest half-hours you do not use: {show(cheap)}. Dearest you do not use: {show(dear)}."
    )


class Market:
    """Keeps every bid it accepts. Two bids for one day are two real trades, unless they carry the same key."""

    def __init__(self, path: Path) -> None:
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("create table if not exists bids (id integer primary key, day text, plan text, key text unique)")

    def submit(self, day: str, plan: Plan, key: str | None = None) -> str:
        broken = errors(plan)
        if broken:
            return "rejected: " + " ".join(broken)
        added = self.db.execute("insert or ignore into bids (day, plan, key) values (?, ?, ?)", (day, plan.as_json(), key))
        return "accepted" if added.rowcount else "already have it"

    def bids(self, day: str) -> int:
        row = self.db.execute("select count(*) from bids where day = ?", (day,)).fetchone()
        return int(row[0])
