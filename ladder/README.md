# Orchestration ladder

One job, run five ways: plan a day of battery trading, then send one bid. Then each version is killed halfway and started again.

**Without an idempotency key, all five sent the bid twice.** With one, none did.

![Pick a way to run the job, kill it, and see how many bids the market gets](docs/results.png)

## What came out

| | Level | Built with | Backtest, 7 days | Model calls | Calls repeated after a kill |
|---|---|---|---|---|---|
| | Plain code | dynamic programming | **£516** | 0 | 0 |
| 1 | One prompt | one HTTP call | -£70 | 7 | all |
| 2 | Agent with a tool | PydanticAI, checker over MCP | -£95 | 42 | all |
| 3 | Graph | LangGraph, SQLite checkpoints | -£62 | 15 | none |
| 4 | Graph with a reviewer | level 3 and a review call | -£17 | 33 | none |
| 5 | Durable workflow | DBOS | -£62 | 15 | none |

- **Every price is known in advance, so the plan is arithmetic.** Code finds the best answer and the model never got close.
- **Saved steps save money, not trades.** Levels 3 to 5 restart without asking the model again. The bid still goes out twice, because the process died before it could note that it was sent. LangGraph and DBOS both say steps may run again and should be safe to repeat.
- **The fix is at the edge.** One key per battery per day, checked by the market.

What I would put live: code makes the plan, a durable workflow runs it, a key goes on every bid.

## Run it

Python 3.12+ and [uv](https://docs.astral.sh/uv/). No AI keys and no model: the model's answers are recorded in `data/tape.jsonl`.

```bash
uv sync
uv run pytest -q                       # includes 20 real kills, about a minute
uv run python -m ladder.run crash      # the kill test, with scripted answers

uv run python -m ladder.tape &         # replays the recorded answers
uv run python -m ladder.run measure    # rebuilds the numbers and results.html
```

To record another model, start the tape with `--model-url http://localhost:8111/v1` (any OpenAI-style server) and an empty `data/tape.jsonl`.

## How it works

- `ladder/market.py`: the rules, the best possible plan, and a pretend market that remembers every bid.
- `ladder/levels.py`: the five versions. They share the prompt, the checker's words and the step that sends the bid.
- `ladder/tape.py`: sits in front of the model, counts calls and records answers.
- `ladder/run.py`: runs each level in its own process. A kill is a real `SIGKILL`, just before or just after the bid goes out.

## Limits

- One small model, Qwen3 4B, on a two-core server. A bigger one may plan better; I have not tested one. The kill test does not depend on the model.
- Seven days: every fourth day from 1 to 25 December 2026, fixed before the first run.
- The agent used all six of its turns checking on every day, so code bids the best plan it had checked.
- The market is pretend. A real one also has gate closure, fees and partial fills.

Prices: Elexon BMRS market index, under the [Elexon open data licence](https://www.elexon.co.uk/operations-settlement/bsc-central-services/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/).
