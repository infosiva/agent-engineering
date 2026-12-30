"""The same job at five levels: plan one battery day, then send one bid to the market.

    1 prompt    one model call
    2 tools     the model decides when to use a checker (PydanticAI, over MCP)
    3 graph     code decides: propose, check, try again (LangGraph, saved to SQLite after each step)
    4 team      level 3 plus a second model call that reviews each plan
    5 durable   level 3 as a workflow that restarts itself (DBOS)

`crash_at` kills the process for real (SIGKILL) at a chosen moment. `key` sends the day as an idempotency key.
"""

import json
import os
import re
import signal
import sqlite3
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from ladder.market import Market, Plan, errors, feedback, prices, profit

TAPE_URL = os.environ.get("LADDER_TAPE", "http://127.0.0.1:8112/v1")
ROUNDS = 3

RULES = (
    "You plan one day for a battery. Buy power in 4 cheap half-hours and sell it in 4 expensive half-hours. "
    "The battery starts empty, so every sale needs an earlier purchase. "
    'Answer only with JSON: {"buy": [..], "sell": [..]}, using half-hour numbers 1 to 48.'
)
HOURS = {"type": "array", "items": {"type": "integer"}}
SHAPE = {"type": "object", "properties": {"buy": HOURS, "sell": HOURS}, "required": ["buy", "sell"]}
REVIEW = (
    "You review a battery plan made by someone else. Compare it with the prices. "
    "In at most two sentences, say which half-hours to swap and for which. If nothing is better, say: keep it."
)


def question(day: str) -> str:
    return "Prices in pounds per MWh by half-hour:\n" + "\n".join(f"{i}: {p:.0f}" for i, p in enumerate(prices(day), 1))


def ask(messages: list[dict[str, str]], as_json: bool = True) -> str:
    body: dict[str, Any] = {"model": "local", "messages": messages, "temperature": 0, "max_tokens": 160}
    if as_json:
        body["response_format"] = {"type": "json_object", "schema": SHAPE}
    request = urllib.request.Request(
        f"{TAPE_URL}/chat/completions", json.dumps(body).encode(), {"content-type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=900) as reply:
        return str(json.load(reply)["choices"][0]["message"]["content"])


def read_plan(text: str) -> Plan:
    """Takes the last JSON object in the answer. Anything unreadable becomes an empty plan, which trades nothing."""
    for raw in reversed(re.findall(r"\{[^{}]*\}", text)):
        try:
            data = json.loads(raw)
            return Plan(tuple(sorted(int(h) for h in data["buy"])), tuple(sorted(int(h) for h in data["sell"])))
        except (ValueError, KeyError, TypeError):
            continue
    return Plan((), ())


def crash(point: str) -> None:
    if os.environ.get("LADDER_CRASH") == point:
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGKILL)


def send(home: Path, day: str, plan: Plan, use_key: bool) -> str:
    """The step that touches the world. A crash after `submit` is the nasty one: the market has the bid, we have no note of it."""
    crash("before_send")
    said = Market(home / "market.sqlite").submit(day, plan, f"battery-1/{day}" if use_key else None)
    crash("after_send")
    return said


# 1 prompt ------------------------------------------------------------------------------------------------------------


def level1(home: Path, day: str, use_key: bool) -> Plan:
    plan = read_plan(ask([{"role": "system", "content": RULES}, {"role": "user", "content": question(day)}]))
    send(home, day, plan, use_key)
    return plan


# 2 tools -------------------------------------------------------------------------------------------------------------


def level2(home: Path, day: str, use_key: bool) -> Plan:
    from fastmcp.client.transports import StdioTransport
    from pydantic_ai import Agent, capture_run_messages
    from pydantic_ai.exceptions import UsageLimitExceeded
    from pydantic_ai.mcp import MCPToolset
    from pydantic_ai.messages import ToolCallPart
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.usage import UsageLimits

    checker = MCPToolset(StdioTransport(sys.executable, ["-m", "ladder.tools"], env={**os.environ, "LADDER_DAY": day}))
    model = OpenAIChatModel("local", provider=OpenAIProvider(base_url=TAPE_URL, api_key="none"))
    agent = Agent(
        model,
        instructions=RULES + " Use check_plan to test and improve your plan before you answer.",
        toolsets=[checker],
        model_settings={"temperature": 0, "max_tokens": 160},
    )
    with capture_run_messages() as messages:
        try:
            text = str(agent.run_sync(question(day), usage_limits=UsageLimits(request_limit=2 * ROUNDS)).output)
            plan = read_plan(text)
        except UsageLimitExceeded:  # still checking when its turns ran out: use the best plan it checked
            checked = [part.args_as_json_str() for m in messages for part in m.parts if isinstance(part, ToolCallPart)]
            plan = pick(day, checked)
    send(home, day, plan, use_key)
    return plan


# 3 graph and 4 team --------------------------------------------------------------------------------------------------


class Work(TypedDict, total=False):
    day: str
    tries: list[str]  # plans so far, as JSON
    notes: list[str]  # what came back for each
    final: str


def talk(day: str, tries: list[str], notes: list[str]) -> list[dict[str, str]]:
    messages = [{"role": "system", "content": RULES}, {"role": "user", "content": question(day)}]
    for plan, note in zip(tries, notes, strict=True):
        messages += [
            {"role": "assistant", "content": plan},
            {"role": "user", "content": f"{note} Send a plan that earns more, as JSON."},
        ]
    return messages


def propose(day: str, tries: list[str], notes: list[str]) -> str:
    return read_plan(ask(talk(day, tries, notes))).as_json()


def review(day: str, plan: str, note: str) -> str:
    text = f"{question(day)}\n\nPlan: {plan}\nChecker: {note}"
    return ask([{"role": "system", "content": REVIEW}, {"role": "user", "content": text}], as_json=False).strip()


def pick(day: str, tries: list[str]) -> Plan:
    """The best plan the rules allow. None allowed means no trade: code has the last word, not the model."""
    allowed = [p for p in map(read_plan, tries) if not errors(p)]
    return max(allowed, key=lambda p: profit(p, prices(day)), default=Plan((), ()))


def finished(tries: list[str]) -> bool:
    return len(tries) >= ROUNDS or (len(tries) > 1 and tries[-1] in tries[:-1])


def graph_level(home: Path, day: str, use_key: bool, team: bool) -> Plan:
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph

    def do_propose(state: Work) -> Work:
        return {"tries": [*state["tries"], propose(day, state["tries"], state["notes"])]}

    def do_check(state: Work) -> Work:
        note = feedback(read_plan(state["tries"][-1]), prices(day))
        if team and not finished(state["tries"]):
            note += " Reviewer: " + review(day, state["tries"][-1], note)
        return {"notes": [*state["notes"], note]}

    def do_send(state: Work) -> Work:
        plan = pick(day, state["tries"])
        send(home, day, plan, use_key)
        return {"final": plan.as_json()}

    g = StateGraph(Work)
    g.add_node("propose", do_propose)
    g.add_node("check", do_check)
    g.add_node("send", do_send)
    g.add_edge(START, "propose")
    g.add_edge("propose", "check")
    g.add_conditional_edges("check", lambda w: "send" if finished(w["tries"]) else "propose", ["send", "propose"])
    g.add_edge("send", END)
    saver = SqliteSaver(sqlite3.connect(home / "graph.sqlite", check_same_thread=False))
    app = g.compile(checkpointer=saver)
    config: Any = {"configurable": {"thread_id": day}}
    started = bool(app.get_state(config).values)
    begin: Any = None if started else {"day": day, "tries": [], "notes": []}
    app.invoke(begin, config, durability="sync")
    return read_plan(app.get_state(config).values["final"])


def level3(home: Path, day: str, use_key: bool) -> Plan:
    return graph_level(home, day, use_key, team=False)


def level4(home: Path, day: str, use_key: bool) -> Plan:
    return graph_level(home, day, use_key, team=True)


# 5 durable -----------------------------------------------------------------------------------------------------------


def level5(home: Path, day: str, use_key: bool) -> Plan:
    from dbos import DBOS, SetWorkflowID

    DBOS(
        config={
            "name": "battery-desk",
            "system_database_url": f"sqlite:///{home / 'dbos.sqlite'}",
            "application_version": "1",
            "log_level": "ERROR",
        }
    )

    @DBOS.step()
    def think(tries: list[str], notes: list[str]) -> str:
        return propose(day, tries, notes)

    @DBOS.step()
    def bid(plan: str) -> str:
        return send(home, day, read_plan(plan), use_key)

    @DBOS.workflow()
    def trade() -> str:
        tries: list[str] = []
        notes: list[str] = []
        while not finished(tries):
            tries.append(think(tries, notes))
            notes.append(feedback(read_plan(tries[-1]), prices(day)))
        plan = pick(day, tries).as_json()
        bid(plan)
        return plan

    DBOS.launch()  # picks up any workflow the last process left unfinished
    try:
        with SetWorkflowID(f"battery-1/{day}"):
            return read_plan(DBOS.start_workflow(trade).get_result())
    finally:
        DBOS.destroy()


LEVELS: dict[int, tuple[str, Callable[[Path, str, bool], Plan]]] = {
    1: ("One prompt", level1),
    2: ("Agent with a tool", level2),
    3: ("Graph", level3),
    4: ("Graph with a reviewer", level4),
    5: ("Durable workflow", level5),
}

if __name__ == "__main__":  # one level, one day, in its own process, so a crash is a real crash
    number, where, which_day, keyed = sys.argv[1:5]
    done = LEVELS[int(number)][1](Path(where), which_day, keyed == "key")
    print(done.as_json())
