"""The lead pipeline: intake -> qualify -> wait for human -> send + update CRM.

Nothing reaches the lead until a person approves. Every step is timed and
logged; any failure is logged, alerted to Slack, and can be retried.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from .config import Settings
from .executor import ExecutionError, execute_approved
from .llm import LLM
from .mailer import send_email
from .qualify import qualify_lead
from .runlog import RunLog
from .slack import Slack


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Pipeline:
    def __init__(self, settings: Settings, mcp_target: Any, runlog: RunLog | None = None,
                 llm: LLM | None = None, slack: Slack | None = None):
        self.s = settings
        self.mcp_target = mcp_target
        self.log = runlog or RunLog(settings.runlog_path)
        self.llm = llm or LLM(settings)
        self.slack = slack or Slack(settings)

    # ------------------------------------------------------------------ intake
    async def intake(self, lead: dict, post_to_slack: bool = True) -> dict:
        run_id = self.log.create_run(lead, self.llm.mode)
        try:
            t0 = time.perf_counter()
            with self.log.step(run_id, "qualify") as info:
                res = await qualify_lead(self.llm, lead)
                q = res.qualification
                info["detail"] = f"{q['score']} -> {q['recommended_stage']}"
            cost = self.s.cost_usd(res.input_tokens, res.output_tokens)
            self.log.add_usage(run_id, res.input_tokens, res.output_tokens, cost)
            self.log.update(run_id, qualification=q, qualify_ms=int((time.perf_counter() - t0) * 1000), status="qualified")

            if post_to_slack and self.s.slack_enabled:
                with self.log.step(run_id, "slack_approval_request") as info:
                    channel, ts = await self.slack.post_approval(run_id, lead, q, cost, self.llm.mode)
                    info["detail"] = f"posted to {channel}"
                self.log.update(run_id, slack_channel=channel, slack_ts=ts)

            self.log.update(run_id, status="awaiting_approval")
        except Exception as exc:
            self.log.update(run_id, status="error", error=f"intake: {exc}")
            await self.slack.alert(f"Lead pipeline run `{run_id}` failed during intake ({lead.get('email')}): {exc}")
        return self.log.get(run_id)

    # ---------------------------------------------------------------- decision
    async def decide(self, run_id: str, approve: bool, by: str = "dashboard") -> dict:
        run = self.log.get(run_id)
        if run is None:
            raise KeyError(run_id)

        if not approve:
            if self.log.claim(run_id, "awaiting_approval", "rejected", decided_by=by, decided_at=_now()):
                with self.log.step(run_id, "rejected"):
                    pass
                await self._safe_mark(run, f"❌ Rejected by {by}. Nothing was sent. (run `{run_id}`)")
            return self.log.get(run_id)

        # Atomic claim: a double-click or a retried Slack callback can't send twice.
        if not self.log.claim(run_id, "awaiting_approval", "approved", decided_by=by, decided_at=_now()):
            return self.log.get(run_id)
        return await self._send_and_update(run_id, by)

    async def retry(self, run_id: str) -> dict:
        """Recover a run that failed after approval. The email step is skipped if it already succeeded."""
        if not self.log.claim(run_id, "error", "approved"):
            return self.log.get(run_id)
        self.log.update(run_id, error=None)
        return await self._send_and_update(run_id, self.log.get(run_id).get("decided_by") or "retry")

    async def _send_and_update(self, run_id: str, by: str) -> dict:
        run = self.log.get(run_id)
        lead, q = run["lead"], run["qualification"]
        email_done = any(s["name"] == "send_email" and s["status"] == "ok" for s in run["steps"])
        try:
            if not email_done:
                with self.log.step(run_id, "send_email") as info:
                    sent = send_email(lead["email"], q["follow_up_subject"], q["follow_up_body"], run_id)
                    info["detail"] = sent

            t0 = time.perf_counter()
            try:
                with self.log.step(run_id, "crm_update_via_mcp") as info:
                    res = await execute_approved(self.llm, self.mcp_target, lead, q)
                    info["detail"] = {"summary": res.summary, "tools": [c["tool"] for c in res.tool_calls]}
            except ExecutionError as exc:
                self.log.update(run_id, execution={"tool_calls": exc.tool_calls})
                raise
            cost = self.s.cost_usd(res.input_tokens, res.output_tokens)
            self.log.add_usage(run_id, res.input_tokens, res.output_tokens, cost)
            self.log.update(
                run_id,
                status="completed",
                execute_ms=int((time.perf_counter() - t0) * 1000),
                execution={"summary": res.summary, "tool_calls": res.tool_calls},
            )
            await self._safe_mark(run, f"✅ Approved by {by}. Email sent to {lead['email']} and CRM updated: {res.summary} (run `{run_id}`)")
        except Exception as exc:
            self.log.update(run_id, status="error", error=str(exc))
            sent_note = "Email WAS sent; " if (email_done or self._email_ok(run_id)) else "Email was NOT sent; "
            await self.slack.alert(
                f"Run `{run_id}` ({lead['email']}) failed after approval. {sent_note}error: {exc}. "
                f"Retry: POST {self.s.public_base_url}/runs/{run_id}/retry or use the dashboard."
            )
            await self._safe_mark(run, f"⚠️ Approved by {by} but failed: {exc} (run `{run_id}`, alert sent)")
        return self.log.get(run_id)

    def _email_ok(self, run_id: str) -> bool:
        return any(s["name"] == "send_email" and s["status"] == "ok" for s in self.log.get(run_id)["steps"])

    async def _safe_mark(self, run: dict, text: str) -> None:
        try:
            await self.slack.mark_decided(run.get("slack_channel"), run.get("slack_ts"), text)
        except Exception as exc:  # updating Slack must never undo real work
            print(f"[slack update failed] {exc}")
