"""Every run and every step is written to SQLite: what happened, how long it took, what it cost.

Swap this module for Postgres or Google Sheets without touching the rest.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL,
  llm_mode TEXT NOT NULL,
  lead TEXT NOT NULL,
  qualification TEXT,
  execution TEXT,
  input_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  cost_usd REAL DEFAULT 0,
  qualify_ms INTEGER,
  execute_ms INTEGER,
  decided_by TEXT,
  decided_at TEXT,
  slack_channel TEXT,
  slack_ts TEXT,
  error TEXT
);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL REFERENCES runs(id),
  name TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at TEXT NOT NULL,
  duration_ms INTEGER NOT NULL,
  detail TEXT
);
"""

JSON_FIELDS = ("lead", "qualification", "execution")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunLog:
    def __init__(self, path: str = "data/runs.sqlite"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def create_run(self, lead: dict, llm_mode: str) -> str:
        run_id = uuid.uuid4().hex[:8]
        self.db.execute(
            "INSERT INTO runs (id, created_at, status, llm_mode, lead) VALUES (?,?,?,?,?)",
            (run_id, _now(), "received", llm_mode, json.dumps(lead)),
        )
        self.db.commit()
        return run_id

    def update(self, run_id: str, **fields) -> None:
        for k in JSON_FIELDS:
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))
        self.db.commit()

    def add_usage(self, run_id: str, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        self.db.execute(
            "UPDATE runs SET input_tokens=input_tokens+?, output_tokens=output_tokens+?, cost_usd=cost_usd+? WHERE id=?",
            (input_tokens, output_tokens, cost_usd, run_id),
        )
        self.db.commit()

    def claim(self, run_id: str, from_status: str, to_status: str, **fields) -> bool:
        """Atomic status change. Returns False if someone else already acted.
        This is what stops a double-clicked Approve (or a retried webhook) from sending twice."""
        extra = "".join(f", {k}=?" for k in fields)
        cur = self.db.execute(
            f"UPDATE runs SET status=?{extra} WHERE id=? AND status=?",
            (to_status, *fields.values(), run_id, from_status),
        )
        self.db.commit()
        return cur.rowcount == 1

    @contextmanager
    def step(self, run_id: str, name: str):
        """Time a step and record ok/error. Re-raises errors after logging them."""
        started, t0 = _now(), time.perf_counter()
        info: dict = {}
        try:
            yield info
        except Exception as exc:
            self._step(run_id, name, "error", started, t0, str(exc))
            raise
        self._step(run_id, name, "ok", started, t0, info.get("detail", ""))

    def _step(self, run_id, name, status, started, t0, detail) -> None:
        ms = int((time.perf_counter() - t0) * 1000)
        self.db.execute(
            "INSERT INTO steps (run_id, name, status, started_at, duration_ms, detail) VALUES (?,?,?,?,?,?)",
            (run_id, name, status, started, ms, detail if isinstance(detail, str) else json.dumps(detail)),
        )
        self.db.commit()

    # -- reads -------------------------------------------------------------
    def _row(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        for k in JSON_FIELDS:
            if d.get(k):
                d[k] = json.loads(d[k])
        return d

    def get(self, run_id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            return None
        run = self._row(row)
        run["steps"] = [dict(r) for r in self.db.execute("SELECT * FROM steps WHERE run_id=? ORDER BY id", (run_id,))]
        return run

    def list(self, limit: int = 50, with_steps: bool = False) -> list[dict]:
        rows = self.db.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        runs = [self._row(r) for r in rows]
        if with_steps and runs:
            ids = [r["id"] for r in runs]
            marks = ",".join("?" * len(ids))
            by_run: dict[str, list] = {}
            for st in self.db.execute(f"SELECT run_id, name, status, started_at, duration_ms FROM steps WHERE run_id IN ({marks}) ORDER BY id", ids):
                by_run.setdefault(st["run_id"], []).append(dict(st))
            for r in runs:
                r["steps"] = by_run.get(r["id"], [])
        return runs

    def metrics(self) -> dict:
        r = self.db.execute(
            """SELECT COUNT(*) total,
                      SUM(status='completed') completed,
                      SUM(status='rejected') rejected,
                      SUM(status='error') errors,
                      SUM(status='awaiting_approval') waiting,
                      AVG(qualify_ms) avg_qualify_ms,
                      AVG(execute_ms) avg_execute_ms,
                      AVG(CASE WHEN status IN ('completed','rejected') THEN cost_usd END) avg_cost_usd
               FROM runs"""
        ).fetchone()
        m = {k: (r[k] or 0) for k in r.keys()}
        finished = m["completed"] + m["errors"]
        m["error_rate"] = round(m["errors"] / finished, 3) if finished else 0
        return m

    def to_csv(self) -> str:
        buf = io.StringIO()
        cols = ["id", "created_at", "status", "llm_mode", "email", "company", "score", "stage",
                "qualify_ms", "execute_ms", "input_tokens", "output_tokens", "cost_usd", "decided_by", "error"]
        w = csv.writer(buf)
        w.writerow(cols)
        for run in self.list(10_000):
            q = run.get("qualification") or {}
            w.writerow([run["id"], run["created_at"], run["status"], run["llm_mode"], run["lead"].get("email"),
                        run["lead"].get("company"), q.get("score"), q.get("recommended_stage"), run["qualify_ms"],
                        run["execute_ms"], run["input_tokens"], run["output_tokens"], run["cost_usd"],
                        run["decided_by"], run["error"]])
        return buf.getvalue()
