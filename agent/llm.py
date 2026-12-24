"""Thin wrapper around the Claude Messages API (plain httpx, see claude_http.py), plus an offline mock.

The mock returns responses with the same shape as the real SDK (content
blocks, stop_reason, usage) so the rest of the code can't tell the
difference. It exists so the repo runs and tests pass without an API key;
the Loom demo uses the real model.
"""

from __future__ import annotations

import json
import re
import uuid
from types import SimpleNamespace as NS
from typing import Any

from .config import Settings


class LLM:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.mode = settings.llm_mode
        if self.mode == "claude":
            from .claude_http import ClaudeHTTP

            self._client = ClaudeHTTP(api_key=settings.anthropic_api_key)
        else:
            self._client = None

    async def create(self, **kwargs: Any):
        kwargs.setdefault("model", self.settings.model)
        if self._client is not None:
            return await self._client.messages.create(**kwargs)
        return _mock_response(**kwargs)


# --------------------------------------------------------------------------
# Offline mock
# --------------------------------------------------------------------------

FREE_EMAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com"}


def _usage(inp: int = 0, out: int = 0):
    return NS(input_tokens=inp, output_tokens=out)


def _tool_use(name: str, args: dict):
    return NS(type="tool_use", id=f"toolu_{uuid.uuid4().hex[:12]}", name=name, input=args)


def _text(text: str):
    return NS(type="text", text=text)


def _mock_response(**kwargs):
    tool_names = [t["name"] for t in kwargs.get("tools") or []]
    if tool_names == ["record_qualification"]:
        lead = json.loads(_first_user_text(kwargs["messages"]).split("LEAD JSON:", 1)[1])
        return NS(content=[_tool_use("record_qualification", mock_qualify(lead))], stop_reason="tool_use", usage=_usage())
    return _mock_execute_step(kwargs["messages"])


def _first_user_text(messages: list) -> str:
    content = messages[0]["content"]
    return content if isinstance(content, str) else content[0]["text"]


def mock_qualify(lead: dict) -> dict:
    """Keyword rules standing in for Claude's judgement (offline mode only)."""
    text = f"{lead.get('message', '')} {lead.get('company', '')}".lower()
    domain = lead.get("email", "").split("@")[-1].lower()
    signals = sum(
        bool(re.search(p, text))
        for p in [r"budget|\$\s?\d|\d+k", r"asap|this month|next month|weeks?|urgent", r"crm|follow[- ]?up|automat|leads?|support"]
    )
    spam = bool(re.search(r"job|intern|resume|cv|seo backlinks|crypto", text))
    if spam or signals == 0:
        score, stage = "cold", "disqualified"
    elif signals >= 2 and domain not in FREE_EMAIL:
        score, stage = "hot", "sales_qualified"
    else:
        score, stage = "warm", "marketing_qualified"
    first = (lead.get("name") or "there").split()[0]
    reason = {
        "hot": "Clear automation need with budget/timeline signals from a business domain.",
        "warm": "Relevant need but budget or timeline is unclear.",
        "cold": "No clear automation need or not a buying enquiry.",
    }[score]
    body = (
        f"Hi {first},\n\nThanks for reaching out about {lead.get('company') or 'your project'}. "
        + (
            "From your message it sounds like automating this could save your team real time. "
            "Would a 20-minute call this week work to map out the process? "
            "Before then, roughly how many leads or tickets do you handle per week?"
            if score != "cold"
            else "It doesn't look like we're the right fit for this right now, but feel free to reach out again in future."
        )
        + "\n\nBest,\nAbdullah"
    )
    return {
        "score": score,
        "reason": f"[mock] {reason}",
        "recommended_stage": stage,
        "follow_up_subject": f"Re: {lead.get('company') or 'your enquiry'}",
        "follow_up_body": body,
        "task_title": "Book discovery call" if score == "hot" else ("Send case study and follow up" if score == "warm" else "No action"),
        "task_due_in_days": 1 if score == "hot" else 3,
    }


def _mock_execute_step(messages: list):
    """Follow the 5 EXECUTE_SYSTEM steps by reading previous tool results."""
    brief = json.loads(_first_user_text(messages).split("BRIEF JSON:", 1)[1])
    lead, q = brief["lead"], brief["qualification"]

    calls: list[tuple[str, dict, dict]] = []  # (tool, args, result)
    pending: dict[str, tuple[str, dict]] = {}
    for m in messages[1:]:
        for block in m["content"] if isinstance(m["content"], list) else []:
            btype = block["type"] if isinstance(block, dict) else block.type
            if btype == "tool_use":
                pending[block.id] = (block.name, block.input)
            elif btype == "tool_result":
                name, args = pending[block["tool_use_id"]]
                if block.get("is_error"):
                    return NS(content=[_text(f"Stopped: {name} failed: {block['content']}")], stop_reason="end_turn", usage=_usage())
                calls.append((name, args, json.loads(block["content"])))

    done = [c[0] for c in calls]
    contact_id = None
    for name, _, result in calls:
        if name == "find_contact":
            exact = [m for m in result["matches"] if m["email"] == lead["email"].lower()]
            contact_id = exact[0]["id"] if exact else None
        elif name == "create_contact":
            contact_id = result["id"]

    if "find_contact" not in done:
        return _step("find_contact", {"query": lead["email"]})
    if contact_id is None:
        first, _, last = lead.get("name", "").partition(" ")
        return _step("create_contact", {"email": lead["email"], "first_name": first, "last_name": last, "company": lead.get("company", ""), "phone": lead.get("phone", "")})
    if "update_stage" not in done:
        return _step("update_stage", {"contact_id": contact_id, "stage": q["recommended_stage"]})
    if "add_note" not in done:
        note = f"AI qualification: {q['score'].upper()}. {q['reason']}\n\nEmail sent:\nSubject: {q['follow_up_subject']}\n\n{q['follow_up_body']}"
        return _step("add_note", {"contact_id": contact_id, "body": note})
    if "create_task" not in done:
        return _step("create_task", {"contact_id": contact_id, "title": q["task_title"], "due_in_days": q["task_due_in_days"]})
    return NS(content=[_text(f"Updated contact {contact_id}: stage {q['recommended_stage']}, note added, task created.")], stop_reason="end_turn", usage=_usage())


def _step(name: str, args: dict):
    return NS(content=[_tool_use(name, args)], stop_reason="tool_use", usage=_usage())
