"""Slack: approval message with buttons, message updates, and error alerts."""

from __future__ import annotations

import hashlib
import hmac
import time

import httpx

from .config import Settings

SLACK_API = "https://slack.com/api"


class SlackError(Exception):
    pass


def verify_signature(signing_secret: str, timestamp: str, body: bytes, signature: str, now: float | None = None) -> bool:
    """Slack request signing: https://api.slack.com/authentication/verifying-requests-from-slack"""
    if not (signing_secret and timestamp and signature):
        return False
    try:
        if abs((now or time.time()) - int(timestamp)) > 300:
            return False  # replay protection
    except ValueError:
        return False
    base = f"v0:{timestamp}:".encode() + body
    expected = "v0=" + hmac.new(signing_secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def approval_blocks(run_id: str, lead: dict, q: dict, cost_usd: float, llm_mode: str) -> list[dict]:
    emoji = {"hot": "🔥", "warm": "🌤️", "cold": "🧊"}.get(q["score"], "")
    return [
        {"type": "header", "text": {"type": "plain_text", "text": f"New lead: {lead.get('name', '?')} · {lead.get('company') or 'no company'}"}},
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Email*\n{lead.get('email')}"},
                {"type": "mrkdwn", "text": f"*Score*\n{emoji} {q['score'].upper()}"},
                {"type": "mrkdwn", "text": f"*New stage*\n{q['recommended_stage']}"},
                {"type": "mrkdwn", "text": f"*Source*\n{lead.get('source') or '-'}"},
            ],
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Lead wrote:*\n>{(lead.get('message') or '')[:500]}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Why:* {q['reason']}"}},
        {"type": "divider"},
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Draft email* · _{q['follow_up_subject']}_\n```{q['follow_up_body'][:2500]}```"},
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Then:* task \"{q['task_title']}\" due in {q['task_due_in_days']} day(s)"}},
        {
            "type": "actions",
            "block_id": f"decision_{run_id}",
            "elements": [
                {"type": "button", "action_id": "approve", "style": "primary", "value": run_id, "text": {"type": "plain_text", "text": "Approve & send"}},
                {"type": "button", "action_id": "reject", "style": "danger", "value": run_id, "text": {"type": "plain_text", "text": "Reject"}},
            ],
        },
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"run `{run_id}` · model: {llm_mode} · cost so far ${cost_usd:.4f} · nothing is sent until you approve"}]},
    ]


class Slack:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=10, transport=self._transport)

    async def _api(self, method: str, payload: dict) -> dict:
        async with self._client() as c:
            res = await c.post(f"{SLACK_API}/{method}", json=payload, headers={"Authorization": f"Bearer {self.s.slack_bot_token}"})
        data = res.json()
        if not data.get("ok"):
            raise SlackError(f"Slack {method} failed: {data.get('error', res.status_code)}")
        return data

    async def post_approval(self, run_id: str, lead: dict, q: dict, cost_usd: float, llm_mode: str) -> tuple[str, str] | None:
        if not self.s.slack_enabled:
            return None
        data = await self._api(
            "chat.postMessage",
            {
                "channel": self.s.slack_approval_channel,
                "text": f"New lead {lead.get('email')} scored {q['score']}: approve the follow-up?",
                "blocks": approval_blocks(run_id, lead, q, cost_usd, llm_mode),
            },
        )
        return data["channel"], data["ts"]

    async def mark_decided(self, channel: str | None, ts: str | None, text: str) -> None:
        if not (self.s.slack_enabled and channel and ts):
            return
        await self._api(
            "chat.update",
            {"channel": channel, "ts": ts, "text": text, "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]},
        )

    async def alert(self, text: str) -> bool:
        """Post to the alerts channel. Never raises: alerting must not crash the pipeline."""
        if not self.s.slack_alert_webhook_url:
            print(f"[ALERT] {text}")
            return False
        try:
            async with self._client() as c:
                res = await c.post(self.s.slack_alert_webhook_url, json={"text": f":rotating_light: {text}"})
            return res.status_code == 200
        except httpx.HTTPError as exc:
            print(f"[ALERT FAILED] {exc}: {text}")
            return False
