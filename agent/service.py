"""HTTP API + dashboard.

    uvicorn agent.service:create_app --factory --port 8000

Endpoints
  POST /leads                     new lead webhook (qualify + Slack approval)
  POST /qualify                   qualify only (n8n does the Slack approval itself)
  POST /runs/{id}/approve|reject  decision from the dashboard or n8n
  POST /runs/{id}/retry           recover a failed run
  POST /slack/interactions        Slack button callback (signed)
  GET  /                          live dashboard
  GET  /api/runs, /api/runs/{id}, /api/metrics, /api/crm, /runs.csv
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import parse_qs

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Settings
from .pipeline import Pipeline
from .slack import verify_signature

STATIC = Path(__file__).parent / "static"


class Lead(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    company: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=40)
    message: str = Field(min_length=1, max_length=5000)
    source: str = Field(default="website", max_length=60)


class Decision(BaseModel):
    by: str = "dashboard"


def default_mcp_target(settings: Settings):
    if settings.mcp_server_url:
        return settings.mcp_server_url  # remote MCP server over Streamable HTTP
    from crm_mcp.server import build_server

    return build_server()  # same server, in-process


def create_app(pipeline: Pipeline | None = None) -> FastAPI:
    if pipeline is None:
        load_dotenv()
        settings = Settings()
        pipeline = Pipeline(settings, default_mcp_target(settings))
    p = pipeline
    app = FastAPI(title="Claude Ops Agent", version="1.0.0")
    app.state.pipeline = p
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def get_run(run_id: str) -> dict:
        run = p.log.get(run_id)
        if not run:
            raise HTTPException(404, "run not found")
        return run

    @app.get("/health")
    def health():
        return {"ok": True, "llm_mode": p.llm.mode, "slack": p.s.slack_enabled, "mcp": p.s.mcp_server_url or "in-process"}

    @app.post("/leads")
    async def new_lead(lead: Lead):
        return await p.intake(lead.model_dump(), post_to_slack=True)

    @app.post("/qualify")
    async def qualify_only(lead: Lead):
        run = await p.intake(lead.model_dump(), post_to_slack=False)
        q = run.get("qualification") or {}
        run["slack_text"] = (
            f"*New lead:* {lead.name} · {lead.company or 'no company'} · {lead.email}\n"
            f"*Score:* {q.get('score', '?').upper()}: {q.get('reason', '')}\n"
            f"*Draft:* _{q.get('follow_up_subject', '')}_\n```{q.get('follow_up_body', '')}```\n"
            f"run `{run['id']}`"
        )
        return run

    @app.post("/runs/{run_id}/approve")
    async def approve(run_id: str, d: Decision | None = None):
        get_run(run_id)
        return await p.decide(run_id, True, (d or Decision()).by)

    @app.post("/runs/{run_id}/reject")
    async def reject(run_id: str, d: Decision | None = None):
        get_run(run_id)
        return await p.decide(run_id, False, (d or Decision()).by)

    @app.post("/runs/{run_id}/retry")
    async def retry(run_id: str):
        get_run(run_id)
        return await p.retry(run_id)

    @app.post("/slack/interactions")
    async def slack_interactions(request: Request, background: BackgroundTasks):
        body = await request.body()
        if not verify_signature(
            p.s.slack_signing_secret,
            request.headers.get("X-Slack-Request-Timestamp", ""),
            body,
            request.headers.get("X-Slack-Signature", ""),
        ):
            raise HTTPException(401, "bad Slack signature")
        payload = json.loads(parse_qs(body.decode())["payload"][0])
        action = payload["actions"][0]
        user = payload.get("user", {})
        who = f"@{user.get('username') or user.get('name') or user.get('id', 'slack')}"
        # Slack needs a reply within 3 s, so do the work after responding.
        background.add_task(p.decide, action["value"], action["action_id"] == "approve", who)
        return PlainTextResponse("")

    @app.get("/api/runs")
    def runs(limit: int = 50):
        return p.log.list(limit, with_steps=True)

    @app.get("/api/runs/{run_id}")
    def run_detail(run_id: str):
        return get_run(run_id)

    @app.get("/api/metrics")
    def metrics():
        return {**p.log.metrics(), "llm_mode": p.llm.mode}

    @app.get("/api/crm")
    def crm_snapshot():
        if os.getenv("CRM_BACKEND", "mock").lower() == "mock":
            from crm_mcp.backends.mock import MockCRM

            return MockCRM(seed=False).snapshot()
        return {"note": "Live CRM: open HubSpot to see contacts, notes and tasks."}

    @app.get("/runs.csv")
    def runs_csv():
        return PlainTextResponse(p.log.to_csv(), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=runs.csv"})

    @app.get("/", response_class=HTMLResponse)
    def dashboard():
        return (STATIC / "dashboard.html").read_text()

    return app
