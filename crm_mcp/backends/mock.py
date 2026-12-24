"""SQLite-backed mock CRM so the whole system runs locally with no accounts.

To show the error-alert path without breaking a real CRM, create the file
data/CRM_DOWN (or set MOCK_CRM_FAIL=1) and every call fails until it's removed.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import STAGES, Contact, CRMError

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
  id TEXT PRIMARY KEY,
  email TEXT UNIQUE NOT NULL,
  first_name TEXT DEFAULT '',
  last_name TEXT DEFAULT '',
  company TEXT DEFAULT '',
  phone TEXT DEFAULT '',
  stage TEXT DEFAULT 'lead',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY,
  contact_id TEXT NOT NULL REFERENCES contacts(id),
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  contact_id TEXT NOT NULL REFERENCES contacts(id),
  title TEXT NOT NULL,
  body TEXT DEFAULT '',
  due_at TEXT NOT NULL,
  status TEXT DEFAULT 'open',
  created_at TEXT NOT NULL
);
"""

SEED_CONTACTS = [
    ("sara@brightdental.com", "Sara", "Khan", "Bright Dental", "+1 555 0101", "customer"),
    ("mike@northwindlogistics.com", "Mike", "Reed", "Northwind Logistics", "+1 555 0102", "lead"),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MockCRM:
    name = "mock"

    def __init__(self, path: str | Path | None = None, seed: bool = True):
        self.path = str(path or os.getenv("MOCK_CRM_PATH", "data/mock_crm.sqlite"))
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if seed and not self.db.execute("SELECT 1 FROM contacts LIMIT 1").fetchone():
            for email, fn, ln, co, ph, st in SEED_CONTACTS:
                self.db.execute(
                    "INSERT INTO contacts VALUES (?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:10], email, fn, ln, co, ph, st, _now()),
                )
            self.db.commit()

    # -- helpers -----------------------------------------------------------
    def _check_available(self) -> None:
        # Two ways to simulate an outage for the demo: an env var, or a flag file
        # you can create/delete while everything is running (touch data/CRM_DOWN).
        flag = Path(os.getenv("MOCK_CRM_DOWN_FLAG", "data/CRM_DOWN"))
        if os.getenv("MOCK_CRM_FAIL") == "1" or flag.exists():
            raise CRMError("CRM unavailable: 503 Service Unavailable (simulated outage)")

    def _contact(self, contact_id: str) -> Contact:
        row = self.db.execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
        if not row:
            raise CRMError(f"Contact {contact_id} not found")
        return {k: row[k] for k in ("id", "email", "first_name", "last_name", "company", "phone", "stage")}

    # -- interface ---------------------------------------------------------
    def find_contacts(self, query: str, limit: int = 5) -> list[Contact]:
        self._check_available()
        like = f"%{query.strip().lower()}%"
        rows = self.db.execute(
            """SELECT id FROM contacts
               WHERE lower(email) LIKE ? OR lower(first_name || ' ' || last_name) LIKE ?
                  OR lower(company) LIKE ?
               ORDER BY created_at DESC LIMIT ?""",
            (like, like, like, limit),
        ).fetchall()
        return [self._contact(r["id"]) for r in rows]

    def create_contact(self, email, first_name="", last_name="", company="", phone="") -> Contact:
        self._check_available()
        email = email.strip().lower()
        if self.db.execute("SELECT 1 FROM contacts WHERE email=?", (email,)).fetchone():
            raise CRMError(f"A contact with email {email} already exists")
        cid = uuid.uuid4().hex[:10]
        self.db.execute(
            "INSERT INTO contacts VALUES (?,?,?,?,?,?,?,?)",
            (cid, email, first_name, last_name, company, phone, "lead", _now()),
        )
        self.db.commit()
        return self._contact(cid)

    def update_stage(self, contact_id: str, stage: str) -> Contact:
        self._check_available()
        if stage not in STAGES:
            raise CRMError(f"Unknown stage '{stage}'. Use one of: {', '.join(STAGES)}")
        self._contact(contact_id)
        self.db.execute("UPDATE contacts SET stage=? WHERE id=?", (stage, contact_id))
        self.db.commit()
        return self._contact(contact_id)

    def add_note(self, contact_id: str, body: str) -> dict:
        self._check_available()
        self._contact(contact_id)
        nid = uuid.uuid4().hex[:10]
        self.db.execute("INSERT INTO notes VALUES (?,?,?,?)", (nid, contact_id, body, _now()))
        self.db.commit()
        return {"id": nid, "contact_id": contact_id, "body": body}

    def create_task(self, contact_id: str, title: str, body: str = "", due_in_days: int = 1) -> dict:
        self._check_available()
        self._contact(contact_id)
        tid = uuid.uuid4().hex[:10]
        due = (datetime.now(timezone.utc) + timedelta(days=max(0, int(due_in_days)))).date().isoformat()
        self.db.execute(
            "INSERT INTO tasks VALUES (?,?,?,?,?,?,?)", (tid, contact_id, title, body, due, "open", _now())
        )
        self.db.commit()
        return {"id": tid, "contact_id": contact_id, "title": title, "due_date": due}

    # -- extras for the demo dashboard and tests ----------------------------
    def snapshot(self) -> dict:
        def rows(sql):
            return [dict(r) for r in self.db.execute(sql).fetchall()]

        return {
            "contacts": rows("SELECT * FROM contacts ORDER BY created_at DESC"),
            "notes": rows("SELECT * FROM notes ORDER BY created_at DESC"),
            "tasks": rows("SELECT * FROM tasks ORDER BY created_at DESC"),
        }
