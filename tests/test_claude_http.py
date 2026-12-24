"""The httpx Claude client: request format, tool-use round trip, retries and errors."""

import json

import httpx
import pytest

from agent.claude_http import ClaudeAPIError, ClaudeHTTP


def api_reply(content, stop="end_turn", inp=10, out=5):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-6",
            "content": content, "stop_reason": stop, "usage": {"input_tokens": inp, "output_tokens": out}}


async def test_request_shape_and_tool_round_trip():
    seen = []

    def handler(req):
        seen.append((req.url.path, dict(req.headers), json.loads(req.content)))
        if len(seen) == 1:
            return httpx.Response(200, json=api_reply([
                {"type": "text", "text": "Looking up."},
                {"type": "tool_use", "id": "toolu_1", "name": "find_contact", "input": {"query": "a@b.co"}}], "tool_use", 100, 20))
        return httpx.Response(200, json=api_reply([{"type": "text", "text": "Done."}]))

    c = ClaudeHTTP("sk-test", base_url="https://api.anthropic.com", transport=httpx.MockTransport(handler))
    r1 = await c.messages.create(model="claude-sonnet-5-6", max_tokens=100, system="s",
                                 tools=[{"name": "find_contact", "input_schema": {"type": "object"}}],
                                 messages=[{"role": "user", "content": "hi"}])
    assert r1.stop_reason == "tool_use" and r1.usage.input_tokens == 100
    assert r1.content[1].type == "tool_use" and r1.content[1].input == {"query": "a@b.co"}

    # send the response blocks straight back, as the executor does
    await c.create(model="claude-sonnet-5-6", max_tokens=100, messages=[
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": r1.content},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "{}"}]},
    ])
    path, headers, body = seen[0]
    assert path == "/v1/messages" and headers["x-api-key"] == "sk-test" and headers["anthropic-version"] == "2023-06-01"
    assert body["system"] == "s" and body["tools"][0]["name"] == "find_contact"
    assert seen[1][2]["messages"][1]["content"] == [
        {"type": "text", "text": "Looking up."},
        {"type": "tool_use", "id": "toolu_1", "name": "find_contact", "input": {"query": "a@b.co"}}]


async def test_retries_overloaded_then_succeeds(monkeypatch):
    calls = []

    async def no_sleep(_):
        return None

    monkeypatch.setattr("agent.claude_http.asyncio.sleep", no_sleep)

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(529, json={"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
        return httpx.Response(200, json=api_reply([{"type": "text", "text": "ok"}]))

    r = await ClaudeHTTP("k", transport=httpx.MockTransport(handler)).create(model="m", max_tokens=5, messages=[{"role": "user", "content": "x"}])
    assert r.content[0].text == "ok" and len(calls) == 3


async def test_auth_error_is_clear():
    handler = lambda req: httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})
    with pytest.raises(ClaudeAPIError, match="401 authentication_error: invalid x-api-key"):
        await ClaudeHTTP("bad", transport=httpx.MockTransport(handler)).create(model="m", max_tokens=5, messages=[{"role": "user", "content": "x"}])


async def test_pipeline_runs_on_the_http_client(env, monkeypatch):
    """End to end in 'claude' mode with the API faked at the HTTP level (no SDK involved)."""
    from agent.config import Settings
    from agent.llm import LLM
    from agent.pipeline import Pipeline
    from agent.runlog import RunLog
    from crm_mcp.backends.mock import MockCRM
    from crm_mcp.server import build_server
    from tests.conftest import HOT_LEAD

    monkeypatch.setenv("LLM_MODE", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    crm = MockCRM()
    q = {"score": "hot", "reason": "r", "recommended_stage": "sales_qualified", "follow_up_subject": "s",
         "follow_up_body": "b", "task_title": "Book call", "task_due_in_days": 1}
    step = {"n": 0}

    def handler(req):
        body = json.loads(req.content)
        if [t["name"] for t in body["tools"]] == ["record_qualification"]:
            return httpx.Response(200, json=api_reply([{"type": "tool_use", "id": "t0", "name": "record_qualification", "input": q}], "tool_use"))
        step["n"] += 1
        cid = (crm.find_contacts(HOT_LEAD["email"]) or [{"id": None}])[0]["id"]
        plan = {1: ("find_contact", {"query": HOT_LEAD["email"]}),
                2: ("create_contact", {"email": HOT_LEAD["email"]}),
                3: ("update_stage", {"contact_id": cid, "stage": "sales_qualified"}),
                4: ("add_note", {"contact_id": cid, "body": "note"}),
                5: ("create_task", {"contact_id": cid, "title": "Book call", "due_in_days": 1})}
        if step["n"] in plan:
            name, args = plan[step["n"]]
            return httpx.Response(200, json=api_reply([{"type": "tool_use", "id": f"t{step['n']}", "name": name, "input": args}], "tool_use"))
        return httpx.Response(200, json=api_reply([{"type": "text", "text": "All done."}]))

    llm = LLM(Settings())
    llm._client.transport = httpx.MockTransport(handler)
    p = Pipeline(Settings(), build_server(crm), runlog=RunLog(":memory:"), llm=llm)
    run = await p.intake(HOT_LEAD)
    run = await p.decide(run["id"], True, "test")
    assert run["status"] == "completed", run["error"]
    assert crm.find_contacts(HOT_LEAD["email"])[0]["stage"] == "sales_qualified"
    assert run["input_tokens"] > 0


async def test_qualify_retries_when_model_skips_the_tool():
    from agent.qualify import qualify_lead
    q = {"score": "warm", "reason": "r", "recommended_stage": "marketing_qualified", "follow_up_subject": "s",
         "follow_up_body": "b", "task_title": "t", "task_due_in_days": 2}
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        if len(calls) == 1:  # model answers in prose (with a thinking block) instead of calling the tool
            return httpx.Response(200, json=api_reply([{"type": "thinking", "thinking": "hmm", "signature": "sig"},
                                                       {"type": "text", "text": "Looks warm."}]))
        return httpx.Response(200, json=api_reply([{"type": "tool_use", "id": "t1", "name": "record_qualification", "input": q}], "tool_use"))

    class L:
        mode = "claude"
        def __init__(self):
            self.c = ClaudeHTTP("k", transport=httpx.MockTransport(handler))
        async def create(self, **kw):
            kw.setdefault("model", "m")
            return await self.c.create(**kw)

    res = await qualify_lead(L(), {"name": "A", "email": "a@b.co", "message": "hi"})
    assert res.qualification["score"] == "warm" and len(calls) == 2
    assert calls[0]["tool_choice"] == {"type": "auto"}
    resent = calls[1]["messages"][1]["content"]
    assert resent[0] == {"type": "thinking", "thinking": "hmm", "signature": "sig"}  # passed back unchanged
    assert res.input_tokens == 20
