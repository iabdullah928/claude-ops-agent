"""Drive the pipeline with real Anthropic SDK response objects (scripted, no network)
to prove the code handles the live API's shapes, recovers from a tool error,
and computes cost from token usage."""

import pytest

try:  # optional: on some Windows machines Application Control blocks the SDK's compiled parts
    from anthropic.types import Message, TextBlock, ToolUseBlock, Usage
except ImportError:
    pytest.skip("anthropic SDK not installed or not loadable", allow_module_level=True)

from agent.config import Settings
from agent.pipeline import Pipeline
from agent.runlog import RunLog
from crm_mcp.backends.mock import MockCRM
from crm_mcp.server import build_server
from tests.conftest import HOT_LEAD

QUAL = {
    "score": "hot", "reason": "Clear need and budget.", "recommended_stage": "sales_qualified",
    "follow_up_subject": "Automating your follow-ups", "follow_up_body": "Hi Ayesha, ...\n\nBest,\nAbdullah",
    "task_title": "Book discovery call", "task_due_in_days": 1,
}


def msg(blocks, stop, inp=1000, out=200):
    return Message(id="msg_1", type="message", role="assistant", model="claude-test", content=blocks,
                   stop_reason=stop, stop_sequence=None, usage=Usage(input_tokens=inp, output_tokens=out))


def tool(i, name, args):
    return ToolUseBlock(type="tool_use", id=f"toolu_{i}", name=name, input=args)


class ScriptedClaude:
    mode = "claude"

    def __init__(self, crm):
        self.crm, self.calls = crm, []

    async def create(self, **kw):
        self.calls.append(kw)
        if [t["name"] for t in kw["tools"]] == ["record_qualification"]:
            assert kw["tool_choice"] == {"type": "auto"}
            return msg([tool(0, "record_qualification", QUAL)], "tool_use", 1200, 300)
        n = len(self.calls) - 1  # execution turn number
        if n == 1:
            return msg([TextBlock(type="text", text="Looking up."), tool(1, "find_contact", {"query": HOT_LEAD["email"]})], "tool_use")
        if n == 2:  # model makes a mistake: bad id -> tool error it must see
            return msg([tool(2, "update_stage", {"contact_id": "wrong", "stage": "sales_qualified"})], "tool_use")
        if n == 3:
            last = kw["messages"][-1]["content"][0]
            assert last["is_error"] and "not found" in last["content"]
            return msg([tool(3, "create_contact", {"email": HOT_LEAD["email"], "first_name": "Ayesha"})], "tool_use")
        cid = self.crm.find_contacts(HOT_LEAD["email"])[0]["id"]
        if n == 4:
            return msg([tool(4, "update_stage", {"contact_id": cid, "stage": "sales_qualified"}),
                        tool(5, "add_note", {"contact_id": cid, "body": "hot"})], "tool_use")
        if n == 5:
            return msg([tool(6, "create_task", {"contact_id": cid, "title": "Book discovery call", "due_in_days": 1})], "tool_use")
        return msg([TextBlock(type="text", text="Created contact, set stage, added note and task.")], "end_turn", 2000, 50)


async def test_pipeline_with_real_sdk_shapes(env, monkeypatch):
    monkeypatch.setenv("CLAUDE_INPUT_USD_PER_MTOK", "3")
    monkeypatch.setenv("CLAUDE_OUTPUT_USD_PER_MTOK", "15")
    monkeypatch.setenv("LLM_MODE", "claude")
    crm = MockCRM()
    llm = ScriptedClaude(crm)
    p = Pipeline(Settings(), build_server(crm), runlog=RunLog(":memory:"), llm=llm)

    run = await p.intake(HOT_LEAD)
    assert run["status"] == "awaiting_approval"
    run = await p.decide(run["id"], True, "abdullah")
    assert run["status"] == "completed", run["error"]

    calls = run["execution"]["tool_calls"]
    assert [c["ok"] for c in calls] == [True, False, True, True, True, True]
    # tools were passed to Claude in Anthropic format, discovered from MCP
    exec_tools = {t["name"] for t in llm.calls[1]["tools"]}
    assert "create_task" in exec_tools and "input_schema" in llm.calls[1]["tools"][0]

    # cost = qualify (1200 in, 300 out) + 5 x (1000, 200) + (2000, 50)
    inp, out = 1200 + 5 * 1000 + 2000, 300 + 5 * 200 + 50
    assert run["input_tokens"] == inp and run["output_tokens"] == out
    assert abs(run["cost_usd"] - (inp * 3 + out * 15) / 1e6) < 1e-9
