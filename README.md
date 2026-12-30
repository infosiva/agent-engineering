# Agent engineering

[![CI](https://github.com/infosiva/agent-engineering/actions/workflows/ci.yml/badge.svg)](https://github.com/infosiva/agent-engineering/actions/workflows/ci.yml)

Four working pieces of agent engineering:

- **[Orchestration ladder](ladder/README.md)** (Python): one trading job built with a prompt, an agent, a graph and a durable workflow, then killed halfway. Without a key on each bid, all five bid twice.
- **[Attention gate](gate/README.md)** (Python): a live approval queue for AI agent actions that checks the human is still reading.
- **[Otto](otto/README.md)** (one HTML file, Claude artifact): a personal agent that does its default job when you open it, then chats.
- **[Codebase RAG agent](#codebase-rag-agent)** (Next.js, LangGraph): answers questions about any repo and checks its own answers.

## Attention gate

![A request waiting for approval, with every argument on screen and a hold-to-approve button](docs/gate-review-screen.png)

People stop reading approval prompts. In a [study of 1,053 paid testers](https://claude.com/blog/auto-mode-default-in-claude-code),
13.6% refused a planted dangerous command, and about 5% of those who had already seen 50 prompts.

So the gate plants fake bad requests among the real ones. Approve a fake and it shows you what you missed,
pulls back your recent high-risk approvals and won't take your yes as the last word on high-risk actions until you catch two in a row.

![After approving a planted fake, the wrong words are highlighted](docs/gate-missed-fake.png)

Try it with made-up requests, no AI keys needed (Python 3.12+ and [uv](https://docs.astral.sh/uv/)):

```bash
cd gate && uv sync
export GATE_AGENT_TOKEN=agent-demo GATE_REVIEWERS=siva:siva-demo   # demo only
uv run uvicorn attention_gate.app:from_env --factory --port 8099
uv run python demo.py          # second terminal, same exports
```

Open http://localhost:8099 and sign in with `siva-demo`. Rules, limits and the agent client are in [gate/README.md](gate/README.md).

## Codebase RAG agent

Ingests a repo into Qdrant, then answers questions about it through a LangGraph loop
(`plan → retrieve → synthesize → critique`). If the critique finds the answer isn't
grounded in the retrieved code, it retrieves again, up to twice.

### Stack

| Layer | Choice |
|---|---|
| Framework | Next.js 16 (App Router) |
| Orchestration | LangGraph — `plan → retrieve → synthesize → critique` state graph |
| Vector DB | Qdrant Cloud (free tier) |
| Embeddings | NVIDIA NIM `nv-embedqa-e5-v5` (1024-dim) — same model for ingest + query |
| LLM | Provider fallback (`lib/gateway.ts`): own gateway → Groq → Gemini → OpenRouter → Mistral → Cerebras. A provider with no key is skipped; the first that answers wins |
| Tracing | OpenTelemetry + Langfuse — every node is a traced span |
| Eval | promptfoo (dev-only) |

### Setup

1. `npm install`
2. Create `.env.local` with:
   - `QDRANT_URL` / `QDRANT_API_KEY` — free cluster at [cloud.qdrant.io](https://cloud.qdrant.io)
   - `NVIDIA_API_KEY` — free key at [build.nvidia.com](https://build.nvidia.com)
   - `GROQ_API_KEY` — free key at [console.groq.com](https://console.groq.com) (or any one of `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `CEREBRAS_API_KEY`)
3. Ingest a codebase (defaults to current dir if no path given):
   ```bash
   npx tsx scripts/ingest.ts /path/to/any/repo
   ```
4. Run it:
   ```bash
   npm run dev
   ```
   Open `http://localhost:3000`, ask a question about the repo you ingested.

### How it works

```mermaid
flowchart LR
    u([question]) --> g{guard<br/>lib/guard.ts}
    g -->|injection| x([refused, 400])
    g --> plan[plan<br/>search query] --> ret[retrieve<br/>Qdrant top 5] --> syn[synthesize<br/>chunks fenced as untrusted] --> crit{critique<br/>grounded?}
    crit -->|no, max 2x| ret
    crit -->|yes| ans([answer + sources])
```

- `lib/guard.ts` — every question is cleaned and checked for prompt injection
  before the graph runs; flagged questions are refused. Retrieved chunks are
  wrapped in `<untrusted>` tags so instructions hidden in a repository are
  treated as data, not followed.

- `scripts/ingest.ts` — walks the target repo (skips `node_modules`/`.git`/build
  dirs), chunks text files (`lib/chunk.ts`), embeds each chunk, upserts to Qdrant.
- `app/api/agent/route.ts` — the main endpoint. Runs the full LangGraph loop
  (`lib/graph.ts`): plans a search query, retrieves matching chunks, synthesizes
  an answer grounded only in retrieved context, then critiques itself — if the
  critique fails (answer not supported by context), it loops back to retrieve
  again, up to 2 times.
- `app/api/query/route.ts` — a lower-level endpoint that just does embed +
  vector search, no LLM synthesis. Useful for debugging retrieval quality on
  its own.

### Use it on your own repo

This isn't hardcoded to any one project — `scripts/ingest.ts` takes any path.
Point it at a different repo, wipe/reuse the Qdrant collection, and the same
UI + API work unchanged.

### Deploy

Vercel, zero config beyond the env vars above. The agent and query routes use the
Node.js runtime (not edge) since the LangGraph/OTel deps need Node APIs.
