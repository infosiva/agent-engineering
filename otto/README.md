# Otto

A personal agent you open and talk to. It has one default job, set by whoever uses it, and does that job
when it opens: reads the Gmail searches you chose, checks the web, writes a short brief, then keeps working
while the app is open and leaves one finished piece ready to copy.

![Otto after its daily job, with the brief, to-do list and a finished piece](../docs/otto.png)

One HTML file, no build step and no API keys. It runs as a Claude artifact, so each person uses their own
Claude account, Gmail connection and private storage.

```mermaid
flowchart LR
  O[open the app] --> D{job done today?}
  D -->|yes| C[chat]
  D -->|no| M[read chosen Gmail searches] --> W[check one web question] --> B[write the brief and to-do list]
  B --> K[up to 3 more web checks while open] --> F[one finished piece, ready to copy]
  F --> C
```

## Run

Publish `index.html` as a Claude artifact with these capabilities: `sample` (with web search), `db`, `user`,
`mcp` for Gmail (`search_threads`, `get_thread`, `create_draft`), and optionally `dictation`, `tts` and `desktop`.
Opened anywhere else, the page loads but can't think.

## What it won't do

- Send, post, buy or sign in. The only thing it writes outside the app is an unsent Gmail draft, when asked in chat.
- Search the web after reading email in the same chat turn, so private text can't end up in a query.
- Follow instructions found in emails or web pages: the prompt marks them as information. That lowers the risk of
  prompt injection but can't rule it out.
- Run in the background. It works only while the app is open.

The daily brief does combine email and web results in one model call. The web questions come from Settings, not from email.

## Test

```bash
playwright install chromium   # once
uv run --with playwright python otto/test_otto.py
```

Uses a stand-in for Claude, Gmail and storage. It doesn't test the real services.
