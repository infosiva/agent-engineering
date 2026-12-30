"""Sits between the levels and the model. Counts every call and keeps the answers, so a run can be repeated without a model.

    python -m ladder.tape --model-url http://localhost:8111/v1   record: ask the model when the answer is not on the tape
    python -m ladder.tape                                        replay: only the tape, no model needed
"""

import argparse
import hashlib
import json
import re
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

TAPE = Path(__file__).parent.parent / "data" / "tape.jsonl"


def fingerprint(body: dict[str, Any]) -> str:
    """Same question, same fingerprint. Only the parts that change the answer count."""
    parts = {k: body.get(k) for k in ("messages", "tools", "tool_choice", "temperature", "response_format", "max_tokens")}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:24]


def tidy(reply: dict[str, Any], key: str, had_tools: bool) -> dict[str, Any]:
    """Small local models write tool calls as plain JSON and leave empty <think> tags. Turn both into the standard shape."""
    message = reply["choices"][0]["message"]
    text = re.sub(r"<think>.*?</think>", "", message.get("content") or "", flags=re.S).strip()
    message["content"] = text
    if had_tools and not message.get("tool_calls"):
        try:
            call = json.loads(text.removeprefix("<tool_call>").removesuffix("</tool_call>"))
            function = {"name": call["name"], "arguments": json.dumps(call["arguments"])}
        except (ValueError, KeyError, TypeError):
            return reply
        message["content"] = None
        message["tool_calls"] = [{"id": f"call_{key[:8]}", "type": "function", "function": function}]
        reply["choices"][0]["finish_reason"] = "tool_calls"
    return reply


def for_local_model(body: dict[str, Any]) -> dict[str, Any]:
    """Writes tool calls and their results as plain chat, and asks Qwen3 to answer directly.

    Done here, after the fingerprint, so the levels stay ordinary OpenAI-style code.
    """
    messages: list[dict[str, Any]] = []
    for m in body["messages"]:
        if m.get("tool_calls"):
            call = m["tool_calls"][0]["function"]
            said = json.dumps({"name": call["name"], "arguments": json.loads(call["arguments"])})
            messages.append({"role": "assistant", "content": said})
        elif m["role"] == "tool":
            messages.append({"role": "user", "content": f"check_plan says: {m['content']}"})
        else:
            messages.append({"role": m["role"], "content": m["content"]})
    messages[0]["content"] += " /no_think"
    return {**body, "messages": messages}


class Tape:
    def __init__(self, path: Path, model_url: str | None) -> None:
        self.path, self.model_url = path, model_url
        self.kept: dict[str, dict[str, Any]] = {}
        self.calls: list[dict[str, Any]] = []
        if path.exists():
            for line in path.read_text().splitlines():
                row = json.loads(line)
                self.kept[row["id"]] = row

    def ask(self, body: dict[str, Any]) -> dict[str, Any] | None:
        key = fingerprint(body)
        row = self.kept.get(key)
        if row is None:
            if self.model_url is None:
                return None
            request = urllib.request.Request(
                f"{self.model_url}/chat/completions", json.dumps(for_local_model(body)).encode(), {"content-type": "application/json"}
            )
            start = time.monotonic()
            with urllib.request.urlopen(request, timeout=900) as reply:
                answer = tidy(json.load(reply), key, bool(body.get("tools")))
            row = {"id": key, "seconds": round(time.monotonic() - start, 1), "reply": answer}
            self.kept[key] = row
            with self.path.open("a") as f:
                f.write(json.dumps(row) + "\n")
        usage = row["reply"].get("usage", {})
        self.calls.append({"seconds": row["seconds"], "tokens": usage.get("total_tokens", 0)})
        reply_body: dict[str, Any] = row["reply"]
        return reply_body


class Script:
    """Stands in for the model in the crash test, which is about recovery and not about good answers.

    Uses the checker once if it is offered one, then always gives the same allowed plan.
    """

    PLAN = {"buy": [1, 2, 3, 4], "sell": [37, 38, 39, 40]}

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def ask(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"seconds": 0.0, "tokens": 0})
        message: dict[str, Any] = {"role": "assistant", "content": json.dumps(self.PLAN)}
        finish = "stop"
        if body.get("tools") and not any(m["role"] == "tool" for m in body["messages"]):
            function = {"name": "check_plan", "arguments": json.dumps(self.PLAN)}
            message = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": function}]}
            finish = "tool_calls"
        return {
            "id": "script", "object": "chat.completion", "created": 0, "model": "script",
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }  # fmt: skip


def serve(tape: "Tape | Script", port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def send(self, status: int, body: Any) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            """/calls returns and clears the count since it was last read."""
            seen, tape.calls = tape.calls, []
            self.send(200, seen)

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            answer = tape.ask(body)
            if answer is None:
                self.send(404, {"error": {"message": "Not on the tape. Start it with --model-url to record new answers."}})
            else:
                self.send(200, answer)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--model-url")
    cli.add_argument("--port", type=int, default=8112)
    args = cli.parse_args()
    serve(Tape(TAPE, args.model_url), args.port).serve_forever()
