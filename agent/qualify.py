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
    # The answer must come back as a record_qualification tool call (structured JSON).
    # Some models don't allow forcing a tool, so we ask for it and retry once if it's missing.
    messages = [{"role": "user", "content": "Qualify this inbound lead.\n\nLEAD JSON:" + json.dumps(lead)}]
    in_tok = out_tok = 0
    block = None
    for _ in range(2):
        response = await llm.create(
            max_tokens=2048, system=QUALIFY_SYSTEM, tools=[QUALIFICATION_TOOL],
            tool_choice={"type": "auto"}, messages=messages,
        )
        in_tok += response.usage.input_tokens
        out_tok += response.usage.output_tokens
        block = next((b for b in response.content if b.type == "tool_use" and b.name == "record_qualification"), None)
        if block is not None:
            break
        messages += [{"role": "assistant", "content": response.content},
                     {"role": "user", "content": "Please record your answer by calling the record_qualification tool now."}]
    if block is None:
        raise QualificationError("Model did not return a qualification")
    data = dict(block.input)
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        raise QualificationError(f"Qualification missing fields: {', '.join(missing)}")
    return QualifyResult(data, in_tok, out_tok)
