import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.config import Settings
from agent.pipeline import Pipeline
from agent.runlog import RunLog
from agent.service import create_app
from agent.slack import Slack
from crm_mcp.backends.mock import MockCRM
from crm_mcp.server import build_server

HOT_LEAD = {
    "name": "Ayesha Malik",
    "email": "ayesha@greenleafclinics.com",
    "company": "Greenleaf Clinics",
    "phone": "+92 300 1234567",
    "message": "We get ~200 leads a month and follow-up is manual. Want to automate CRM updates and follow-ups. Budget around $3k, hoping to start next month.",
    "source": "website",
}
COLD_LEAD = {
    "name": "Tom",
    "email": "tom1999@gmail.com",
    "message": "Are you hiring interns? Here is my resume.",
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("CRM_BACKEND", "mock")
    monkeypatch.setenv("MOCK_CRM_PATH", str(tmp_path / "crm.sqlite"))
    monkeypatch.setenv("MOCK_CRM_DOWN_FLAG", str(tmp_path / "CRM_DOWN"))
    monkeypatch.setenv("OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setenv("EMAIL_MODE", "outbox")
    for var in ("SLACK_BOT_TOKEN", "SLACK_APPROVAL_CHANNEL", "SLACK_ALERT_WEBHOOK_URL", "SLACK_SIGNING_SECRET", "MCP_SERVER_URL"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


class FakeSlackAPI:
    """Records every call the app makes to Slack."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        self.calls.append((str(request.url), body))
        if "hooks.slack.com" in str(request.url):
            return httpx.Response(200, text="ok")
        return httpx.Response(200, json={"ok": True, "channel": "C123", "ts": "1700000000.000100"})

    def urls(self) -> list[str]:
        return [u for u, _ in self.calls]


@pytest.fixture
def slack_api():
    return FakeSlackAPI()


def make_client(env, slack_api=None, slack_on=False, monkeypatch=None) -> TestClient:
    if slack_on:
        monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test")
        monkeypatch.setenv("SLACK_APPROVAL_CHANNEL", "#approvals")
        monkeypatch.setenv("SLACK_ALERT_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/X")
        monkeypatch.setenv("SLACK_SIGNING_SECRET", "test-secret")
    settings = Settings()
    crm = MockCRM()
    slack = Slack(settings, transport=httpx.MockTransport(slack_api.handler)) if slack_api else Slack(settings)
    pipeline = Pipeline(settings, build_server(crm), runlog=RunLog(str(env / "runs.sqlite")), slack=slack)
    client = TestClient(create_app(pipeline))
    client.crm = crm
    return client


@pytest.fixture
def client(env):
    return make_client(env)
