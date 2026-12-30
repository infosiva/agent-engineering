"""Agent-side client, standard library only.

    gate = GateClient("http://localhost:8099", token, agent="billing-agent")
    ticket = gate.submit("send_payment", {"amount": 480}, "Pay invoice 2211")   # returns at once
    ...do other work...
    args = gate.wait(ticket)      # the approved args, exactly once, or raises Denied
"""

import json
import time
import urllib.request
from typing import Any


class Denied(Exception):
    pass


class GateClient:
    def __init__(self, url: str, token: str, agent: str) -> None:
        self._url, self._token, self._agent = url.rstrip("/"), token, agent

    def submit(self, tool: str, args: dict[str, Any], reason: str = "") -> str:
        body = {"agent": self._agent, "tool": tool, "args": args, "reason": reason}
        return str(self._call("POST", "/v1/actions", body)["id"])

    def status(self, ticket: str) -> str:
        return str(self._call("GET", f"/v1/actions/{ticket}")["status"])

    def wait(self, ticket: str, timeout: float = 600, every: float = 1) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.status(ticket)
            if status == "allowed":
                args: dict[str, Any] = self._call("POST", f"/v1/actions/{ticket}/claim")["args"]
                return args
            if status not in ("pending", "needs_second"):
                raise Denied(status)
            time.sleep(every)
        raise Denied("timed out")  # no answer is a no

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        req = urllib.request.Request(
            self._url + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"authorization": f"Bearer {self._token}", "content-type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as res:
            data: dict[str, Any] = json.load(res)
            return data
