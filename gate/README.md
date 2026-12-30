# Attention gate

A live approval queue for AI agent actions that tests whether the human approver is still reading,
and tightens itself when they are not.

## Why

Anthropic swapped one permission prompt per session for a dangerous command. Of 1,053 paid testers, 13.6% refused it,
and about 5% of those who had already seen 50 prompts
([Anthropic, August 2026](https://claude.com/blog/auto-mode-default-in-claude-code)).
Approval tools assume the approver is awake. This one checks.

```mermaid
flowchart LR
  A[agent] -->|submit| P{policy}
  P -->|low| OK[allowed]
  P -->|blocked| X[refused]
  P -->|medium, high| Q[live queue]
  T[planted tests] -.->|every 4-8 requests| Q
  Q --> H[approver]
  H -->|approves a real request| S{slipping and high risk?}
  S -->|no| OK
  S -->|yes| SECOND[needs a second person]
  H -->|approves a test| SLIP[slipping: pull back recent high-risk approvals]
  SLIP --> SECOND
  OK -->|claim, once| R[agent runs the exact approved args]
```

## Run

```bash
cd gate && uv sync
export GATE_AGENT_TOKEN=agent-demo GATE_REVIEWERS=siva:siva-demo,asha:asha-demo   # change outside a demo
uv run uvicorn attention_gate.app:from_env --factory --port 8099
uv run python demo.py          # second terminal, same exports: sends made-up requests
```

Open http://localhost:8099 and sign in with `siva-demo`.

## Use from an agent

```python
gate = GateClient("http://localhost:8099", token, agent="billing-agent")
ticket = gate.submit("send_payment", {"amount": 480}, "Pay invoice 2211")  # returns at once
args = gate.wait(ticket)   # the approved args, exactly once, or raises Denied
```

## Use for outreach emails

```bash
GATE_POLICY=policies/outreach.toml uv run uvicorn attention_gate.app:from_env --factory --port 8099
```

Practise with made-up emails: `uv run python demo.py 20 emails`.

Planted tests are then broken copies of real past emails: wrong business, wrong address or an unfilled name.

## Rules

- Unlisted tools count as high risk. Edit `policy.toml` to change risk, test frequency and the tests.
- An approval covers the exact arguments shown and can be claimed once.
- Approve is a press and hold, and unlocks only once the whole request has been on screen. Every argument is shown. Swipe left denies on a phone; no swipe approves.
- After a missed or caught test, the exact wrong words are highlighted.
- Missing a test, or deciding in under 2 seconds on average, marks an approver as slipping.
- A slipping approver can deny, or be the first yes on a high-risk action, never the last.
- Two caught tests in a row clears a miss.
- With a single approver there is nobody else to ask, so a slipping yes goes to the back of the queue to be read again.
- `[[mutations]]` in a policy file turn past real requests into tests with one thing wrong. See `policies/outreach.toml`.
- After 10 approvals and no denial for a medium-risk tool, an alert approver can stop being asked. Never for high risk.

## Limits

- Tool calls are only gated if the agent goes through the client. Keep the real credentials away from the agent.
- The four fixed tests in `policy.toml` will be learned by regular approvers. Add your own, or use mutations.
- The 2-second and 4-8 request settings are starting guesses, not measured values.
- One process, one SQLite file. Needs an always-on host, so not Vercel functions. Put HTTPS in front.

## Checks

```bash
uv run pytest -q && uv run mypy
```

Font: Schibsted Grotesk, SIL Open Font License 1.1.
