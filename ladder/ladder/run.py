"""Runs the levels and writes results.json.

    python -m ladder.run measure    how good, how many calls, how long, on every fourth day of the data (needs ladder.tape running)
    python -m ladder.run crash      kill each level at two moments, start it again, count bids and repeated calls

Both also rebuild results.html.
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ladder.levels import LEVELS, TAPE_URL, read_plan
from ladder.market import DATA, Market, best_plan, errors, prices, profit
from ladder.tape import Script, serve

RESULTS = Path(__file__).parent.parent / "data" / "results.json"
DAYS = list(json.loads(DATA.read_text())["days"])[::4]  # every fourth day, fixed before the first run


def calls() -> list[dict[str, float]]:
    """Model calls since the last time this was asked."""
    with urllib.request.urlopen(TAPE_URL.removesuffix("/v1") + "/calls") as reply:
        seen: list[dict[str, float]] = json.load(reply)
    return seen


def run(level: int, home: Path, day: str, key: bool, crash: str = "", url: str = TAPE_URL) -> str | None:
    """One level in its own process. None means it was killed; anything else unexpected stops the whole run."""
    done = subprocess.run(
        [sys.executable, "-m", "ladder.levels", str(level), str(home), day, "key" if key else "nokey"],
        env={**os.environ, "LADDER_CRASH": crash, "LADDER_TAPE": url},
        capture_output=True,
        text=True,
    )
    if done.returncode == -signal.SIGKILL and crash:
        return None
    if done.returncode:
        raise RuntimeError(f"level {level} on {day} failed:\n{done.stderr[-3000:]}")
    return done.stdout.strip().splitlines()[-1]


def measure() -> list[dict[str, Any]]:
    rows = []
    for day in DAYS:
        best = profit(best_plan(prices(day)), prices(day))
        for level, (name, _) in LEVELS.items():
            with tempfile.TemporaryDirectory() as home:
                calls()
                out = run(level, Path(home), day, key=True)
                made = calls()
                assert out is not None
                plan = read_plan(out)
                traded = Market(Path(home) / "market.sqlite").bids(day) == 1 and bool(plan.buy)
            rows.append(
                {
                    "day": day, "level": level, "name": name, "plan": json.loads(plan.as_json()),
                    "allowed": not errors(plan), "traded": traded,
                    "profit": profit(plan, prices(day)) if traded else 0.0, "best": best,
                    "calls": len(made), "tokens": sum(int(c["tokens"]) for c in made),
                    "seconds": round(sum(c["seconds"] for c in made), 1),
                }
            )  # fmt: skip
            print(rows[-1], flush=True)
    return rows


def crash_test(levels: Iterable[int] = LEVELS, day: str = DAYS[0]) -> list[dict[str, Any]]:
    """Kills each level for real, just before and just after the bid goes out, then starts it again. No model needed."""
    script = Script()
    server = serve(script, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    rows = []
    for level in levels:
        for point in ("before_send", "after_send"):
            for key in (False, True):
                with tempfile.TemporaryDirectory() as home:
                    script.calls.clear()
                    if run(level, Path(home), day, key, crash=point, url=url) is not None:
                        raise RuntimeError(f"level {level} finished, but it should have been killed {point}")
                    first = len(script.calls)
                    run(level, Path(home), day, key, url=url)
                    bids = Market(Path(home) / "market.sqlite").bids(day)
                rows.append(
                    {
                        "level": level, "name": LEVELS[level][0], "killed": point, "key": key,
                        "bids": bids, "calls_first": first, "calls_again": len(script.calls) - first,
                    }
                )  # fmt: skip
    server.shutdown()
    return rows


def page() -> None:
    """One self-contained page with the results in it."""
    data = json.dumps(json.loads(RESULTS.read_text()), separators=(",", ":"))
    template = (Path(__file__).parent / "page.html").read_text()
    (RESULTS.parent.parent / "results.html").write_text(template.replace("/*DATA*/null", data))


if __name__ == "__main__":
    part = {"measure": measure, "crash": crash_test}[sys.argv[1]]()
    kept = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    RESULTS.write_text(json.dumps({**kept, sys.argv[1]: part}, indent=1) + "\n")
    page()
