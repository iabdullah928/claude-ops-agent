"""Step 3 (after human approval): Claude updates the CRM through MCP tools.

The agent discovers the tools from the MCP server at runtime, so the same
code works against the in-process server or a remote one over HTTP.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from mcp import Client

from .llm import LLM
from .prompts import EXECUTE_SYSTEM

MAX_TURNS = 10
REQUIRED_TOOLS = {"update_stage", "add_note", "create_task"}


class ExecutionError(Exception):
    def __init__(self, message: str, tool_calls: list[dict]):
        super().__init__(message)
        self.tool_calls = tool_calls


@dataclass
class ExecutionResult:
    summary: str
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


def _tool_text(result) -> str:
    parts = [c.text for c in result.content if getattr(c, "type", "") == "text"]
    return "\n".join(parts) if parts else json.dumps(result.structured_content or {})


async def execute_approved(llm: LLM, mcp_target: Any, lead: dict, qualification: dict) -> ExecutionResult:
    """mcp_target: an MCPServer instance (in-process) or a URL like http://127.0.0.1:8765/mcp."""
    brief = {"lead": lead, "qualification": qualification}
    messages: list[dict] = [
        {"role": "user", "content": "The follow-up email has been approved and sent. Update the CRM.\n\nBRIEF JSON:" + json.dumps(brief)}
    ]
    calls: list[dict] = []
    in_tok = out_tok = 0

    async with Client(mcp_target) as mcp:
        listed = await mcp.list_tools()
        tools = [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in listed.tools]

        for _ in range(MAX_TURNS):
            response = await llm.create(max_tokens=1024, system=EXECUTE_SYSTEM, tools=tools, messages=messages)
            in_tok += response.usage.input_tokens
            out_tok += response.usage.output_tokens
            messages.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                summary = " ".join(b.text for b in response.content if b.type == "text").strip()
                break

            results = []
            for block in tool_uses:
                result = await mcp.call_tool(block.name, dict(block.input))
                text = _tool_text(result)
                calls.append({"tool": block.name, "args": dict(block.input), "ok": not result.is_error, "result": text[:500]})
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": text, "is_error": bool(result.is_error)})
            messages.append({"role": "user", "content": results})
        else:
            raise ExecutionError(f"Agent did not finish within {MAX_TURNS} turns", calls)

    succeeded = {c["tool"] for c in calls if c["ok"]}
    missing = REQUIRED_TOOLS - succeeded
    if missing:
        failed = [c for c in calls if not c["ok"]]
        detail = failed[-1]["result"] if failed else summary
        raise ExecutionError(f"CRM update incomplete (missing: {', '.join(sorted(missing))}). {detail}", calls)

    return ExecutionResult(summary=summary, tool_calls=calls, input_tokens=in_tok, output_tokens=out_tok)
