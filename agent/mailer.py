"""Sends the approved follow-up email.

EMAIL_MODE=outbox (default) writes each email to data/outbox/ so demos never
email a real person by accident. EMAIL_MODE=smtp sends through any SMTP
server (e.g. a Gmail app password or Mailtrap for testing).
"""

from __future__ import annotations

import json
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path


class MailError(Exception):
    pass


def send_email(to: str, subject: str, body: str, run_id: str) -> dict:
    mode = os.getenv("EMAIL_MODE", "outbox").lower()
    sender = os.getenv("EMAIL_FROM", "abdullah@example.com")

    if mode == "outbox":
        folder = Path(os.getenv("OUTBOX_DIR", "data/outbox"))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{run_id}.json"
        if path.exists():  # idempotent: a retried run never sends twice
            return {"mode": "outbox", "path": str(path), "duplicate": True}
        record = {"from": sender, "to": to, "subject": subject, "body": body, "sent_at": datetime.now(timezone.utc).isoformat()}
        path.write_text(json.dumps(record, indent=2))
        return {"mode": "outbox", "path": str(path)}

    if mode == "smtp":
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = sender, to, subject
        msg["X-Run-Id"] = run_id
        msg.set_content(body)
        try:
            with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=20) as smtp:
                smtp.starttls()
                smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                smtp.send_message(msg)
        except (KeyError, OSError, smtplib.SMTPException) as exc:
            raise MailError(f"SMTP send failed: {exc}") from exc
        return {"mode": "smtp", "to": to}

    raise MailError(f"Unknown EMAIL_MODE '{mode}'")
