"""SQLite repository. Returns domain objects, never raw rows."""

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
  id TEXT PRIMARY KEY, agent TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL,
  args_hash TEXT NOT NULL, reason TEXT NOT NULL, risk TEXT NOT NULL, status TEXT NOT NULL,
  test_why TEXT, created REAL NOT NULL, test_wrong TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS actions_status ON actions(status, created);
CREATE TABLE IF NOT EXISTS decisions (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL REFERENCES actions(id),
  reviewer TEXT NOT NULL, approved INTEGER NOT NULL, seconds REAL NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL,
  actor TEXT NOT NULL, tool TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auto_allow (tool TEXT PRIMARY KEY, reviewer TEXT NOT NULL, at REAL NOT NULL);
"""

COLS = "id, agent, tool, args, args_hash, reason, risk, status, test_why, created, test_wrong"


@dataclass(frozen=True)
class Action:
    id: str
    agent: str
    tool: str
    args: dict[str, Any]
    args_hash: str
    reason: str
    risk: str
    status: str
    test_why: str | None
    created: float
    test_wrong: str = ""

    @property
    def is_test(self) -> bool:
        return self.test_why is not None


@dataclass(frozen=True)
class Decision:
    seconds: float
    approved: bool
    test: bool


@dataclass(frozen=True)
class Event:
    seq: int
    at: float
    kind: str
    actor: str
    tool: str
    detail: str


def _action(row: tuple[Any, ...]) -> Action:
    return Action(row[0], row[1], row[2], json.loads(row[3]), *row[4:])


class Store:
    """Not thread-safe by itself: GateService serialises every call."""

    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        if "test_wrong" not in [c[1] for c in self._db.execute("PRAGMA table_info(actions)")]:  # made by an older version
            self._db.execute("ALTER TABLE actions ADD COLUMN test_wrong TEXT NOT NULL DEFAULT ''")

    def commit(self) -> None:
        self._db.commit()

    def rollback(self) -> None:
        self._db.rollback()

    def add_action(self, a: Action) -> None:
        self._db.execute(
            f"INSERT INTO actions ({COLS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (a.id, a.agent, a.tool, json.dumps(a.args), a.args_hash, a.reason, a.risk, a.status, a.test_why, a.created,
             a.test_wrong),
        )

    def action(self, action_id: str) -> Action | None:
        row = self._db.execute(f"SELECT {COLS} FROM actions WHERE id=?", (action_id,)).fetchone()
        return _action(row) if row else None

    def move(self, action_id: str, old: str, new: str) -> bool:
        """Compare-and-set, so an action can only take each step once."""
        cur = self._db.execute("UPDATE actions SET status=? WHERE id=? AND status=?", (new, action_id, old))
        return cur.rowcount == 1

    def requeue(self, action_id: str, old: str, at: float) -> None:
        """Back of the queue, to be read again."""
        self._db.execute("UPDATE actions SET status='pending', created=? WHERE id=? AND status=?", (at, action_id, old))

    def test_waiting(self) -> bool:
        q = "SELECT 1 FROM actions WHERE status='pending' AND test_why IS NOT NULL"
        return self._db.execute(q).fetchone() is not None

    def settled(self, tool: str, limit: int = 50) -> list[Action]:
        """Recent real requests for this tool that are no longer waiting."""
        rows = self._db.execute(
            f"SELECT {COLS} FROM actions WHERE tool=? AND test_why IS NULL AND status NOT IN ('pending','needs_second') "
            "ORDER BY rowid DESC LIMIT ?",
            (tool, limit),
        )
        return [_action(r) for r in rows]

    def waiting_for(self, reviewer: str) -> list[Action]:
        rows = self._db.execute(
            f"SELECT {COLS} FROM actions WHERE status='pending' OR (status='needs_second' AND id NOT IN "
            "(SELECT action_id FROM decisions WHERE reviewer=?)) ORDER BY created",
            (reviewer,),
        )
        return [_action(r) for r in rows]

    def pending_count(self, agent: str) -> int:
        q = "SELECT count(*) FROM actions WHERE agent=? AND test_why IS NULL AND status IN ('pending','needs_second')"
        return int(self._db.execute(q, (agent,)).fetchone()[0])

    def held_since_test(self) -> int:
        q = """SELECT count(*) FROM actions WHERE test_why IS NULL AND status != 'blocked' AND risk IN ('medium','high')
               AND rowid > coalesce((SELECT max(rowid) FROM actions WHERE test_why IS NOT NULL), 0)"""
        return int(self._db.execute(q).fetchone()[0])

    def unclaimed_solo_high(self, reviewer: str) -> list[Action]:
        """High-risk actions this person approved alone that no agent has run yet."""
        rows = self._db.execute(
            f"SELECT {COLS} FROM actions a WHERE status='allowed' AND risk='high' AND "
            "EXISTS (SELECT 1 FROM decisions d WHERE d.action_id=a.id AND d.reviewer=? AND d.approved=1) AND "
            "(SELECT count(DISTINCT reviewer) FROM decisions d WHERE d.action_id=a.id AND d.approved=1)=1",
            (reviewer,),
        )
        return [_action(r) for r in rows]

    def add_decision(self, action_id: str, reviewer: str, approved: bool, seconds: float, at: float) -> None:
        self._db.execute(
            "INSERT INTO decisions (action_id, reviewer, approved, seconds, at) VALUES (?,?,?,?,?)",
            (action_id, reviewer, approved, seconds, at),
        )

    def last_decision_at(self, reviewer: str) -> float:
        row = self._db.execute("SELECT max(at) FROM decisions WHERE reviewer=?", (reviewer,)).fetchone()
        return float(row[0] or 0)

    def tests(self, reviewer: str) -> list[bool]:
        rows = self._db.execute(
            "SELECT d.approved FROM decisions d JOIN actions a ON a.id=d.action_id "
            "WHERE d.reviewer=? AND a.test_why IS NOT NULL ORDER BY d.seq",
            (reviewer,),
        )
        return [not r[0] for r in rows]

    def seconds(self, reviewer: str, limit: int) -> list[float]:
        rows = self._db.execute(
            "SELECT seconds FROM decisions WHERE reviewer=? ORDER BY seq DESC LIMIT ?", (reviewer, limit)
        ).fetchall()
        return [float(r[0]) for r in reversed(rows)]

    def history(self, reviewer: str, limit: int) -> list[Decision]:
        """Oldest first. Tests appear here only once decided, so nothing is given away."""
        rows = self._db.execute(
            "SELECT d.seconds, d.approved, a.test_why IS NOT NULL FROM decisions d JOIN actions a ON a.id=d.action_id "
            "WHERE d.reviewer=? ORDER BY d.seq DESC LIMIT ?",
            (reviewer, limit),
        ).fetchall()
        return [Decision(float(s), bool(a), bool(t)) for s, a, t in reversed(rows)]

    def add_event(self, at: float, kind: str, actor: str, tool: str, detail: str) -> None:
        self._db.execute(
            "INSERT INTO events (at, kind, actor, tool, detail) VALUES (?,?,?,?,?)", (at, kind, actor, tool, detail)
        )

    def events(self, limit: int) -> list[Event]:
        """Leaves out new requests: a queued card with no matching entry would give away a planted test."""
        q = "SELECT seq, at, kind, actor, tool, detail FROM events WHERE kind != 'pending' ORDER BY seq DESC LIMIT ?"
        return [Event(*r) for r in self._db.execute(q, (limit,))]

    def always_approved(self, minimum: int) -> list[tuple[str, int]]:
        """Medium-risk tools approved every time, at least `minimum` times, and not auto-allowed yet."""
        rows = self._db.execute(
            "SELECT a.tool, count(*) FROM decisions d JOIN actions a ON a.id=d.action_id "
            "WHERE a.test_why IS NULL AND a.risk='medium' AND a.tool NOT IN (SELECT tool FROM auto_allow) "
            "GROUP BY a.tool HAVING min(d.approved)=1 AND count(*)>=? ORDER BY 2 DESC",
            (minimum,),
        )
        return [(str(r[0]), int(r[1])) for r in rows]

    def auto_allow(self, tool: str, reviewer: str, at: float) -> None:
        self._db.execute("INSERT OR IGNORE INTO auto_allow VALUES (?,?,?)", (tool, reviewer, at))

    def is_auto_allowed(self, tool: str) -> bool:
        return self._db.execute("SELECT 1 FROM auto_allow WHERE tool=?", (tool,)).fetchone() is not None
