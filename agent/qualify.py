"""Step 1: Claude reads the lead, scores it and drafts the follow-up."""

from __future__ import annotations

import json
from dataclasses import dataclass

from .llm import LLM
from .prompts import QUALIFICATION_TOOL, QUALIFY_SYSTEM

REQUIRED = QUALIFICATION_TOOL["input_schema"]["required"]


class QualificationError(Exception):
    pass


@dataclass
class QualifyResult:
    qualification: dict
    input_tokens: int
    output_tokens: int


async def qualify_lead(llm: LLM, lead: dict) -> QualifyResult:
    # Forcing the tool call guarantees structured JSON instead of free text.
    response = await llm.create(
        max_tokens=1024,
        system=QUALIFY_SYSTEM,
        tools=[QUALIFICATION_TOOL],
        tool_choice={"type": "tool", "name": "record_qualification"},
        messages=[{"role": "user", "content": "Qualify this inbound lead.\n\nLEAD JSON:" + json.dumps(lead)}],
    )
    block = next((b for b in response.content if b.type == "tool_use"), None)
    if block is None:
        raise QualificationError("Model did not return a qualification")
    data = dict(block.input)
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        raise QualificationError(f"Qualification missing fields: {', '.join(missing)}")
    return QualifyResult(data, response.usage.input_tokens, response.usage.output_tokens)
