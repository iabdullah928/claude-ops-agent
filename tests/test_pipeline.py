import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from agent.slack import verify_signature
from tests.conftest import COLD_LEAD, HOT_LEAD, make_client


def test_hot_lead_end_to_end(client, env):
    run = client.post("/leads", json=HOT_LEAD).json()
    assert run["status"] == "awaiting_approval"
    assert run["qualification"]["score"] == "hot"
    assert not (env / "outbox").exists(), "nothing may be sent before approval"

    run = client.post(f"/runs/{run['id']}/approve", json={"by": "abdullah"}).json()
    assert run["status"] == "completed", run["error"]
    assert [s["name"] for s in run["steps"]] == ["qualify", "send_email", "crm_update_via_mcp"]

    # email sent
    sent = json.loads((env / "outbox" / f"{run['id']}.json").read_text())
    assert sent["to"] == HOT_LEAD["email"]

    # CRM updated through MCP tools: new contact, stage, note, task
    tools = [c["tool"] for c in run["execution"]["tool_calls"]]
    assert tools == ["find_contact", "create_contact", "update_stage", "add_note", "create_task"]
    contact = client.crm.find_contacts(HOT_LEAD["email"])[0]
    assert contact["stage"] == "sales_qualified"
    snap = client.crm.snapshot()
    assert any("Email sent" in n["body"] for n in snap["notes"])
    assert snap["tasks"][0]["title"] == "Book discovery call"


def test_existing_contact_is_not_duplicated(client):
    lead = {**HOT_LEAD, "email": "mike@northwindlogistics.com", "name": "Mike Reed"}
    run = client.post("/leads", json=lead).json()
    run = client.post(f"/runs/{run['id']}/approve").json()
    assert "create_contact" not in [c["tool"] for c in run["execution"]["tool_calls"]]
    assert len(client.crm.find_contacts("northwind")) == 1


def test_reject_sends_nothing(client, env):
    run = client.post("/leads", json=COLD_LEAD).json()
    assert run["qualification"]["score"] == "cold"
    run = client.post(f"/runs/{run['id']}/reject").json()
    assert run["status"] == "rejected"
    assert not (env / "outbox").exists()
    assert client.crm.find_contacts("tom1999") == []


def test_double_approve_sends_once(client, env):
    run_id = client.post("/leads", json=HOT_LEAD).json()["id"]
    client.post(f"/runs/{run_id}/approve")
    again = client.post(f"/runs/{run_id}/approve").json()
    assert again["status"] == "completed"
    assert [s["name"] for s in again["steps"]].count("send_email") == 1
    assert len(client.crm.snapshot()["notes"]) == 1


def test_crm_outage_alerts_and_retry_recovers(env, slack_api, monkeypatch):
    client = make_client(env, slack_api, slack_on=True, monkeypatch=monkeypatch)
    run_id = client.post("/leads", json=HOT_LEAD).json()["id"]

    (env / "CRM_DOWN").touch()  # simulate CRM outage
    run = client.post(f"/runs/{run_id}/approve").json()
    assert run["status"] == "error"
    assert "unavailable" in run["error"]
    alerts = [b for u, b in slack_api.calls if "hooks.slack.com" in u]
    assert alerts and "Email WAS sent" in alerts[-1]["text"]

    (env / "CRM_DOWN").unlink()  # CRM back
    run = client.post(f"/runs/{run_id}/retry").json()
    assert run["status"] == "completed"
    names = [s["name"] for s in run["steps"]]
    assert names.count("send_email") == 1, "retry must not email the lead twice"
    assert names.count("crm_update_via_mcp") == 2
    assert client.crm.find_contacts(HOT_LEAD["email"])[0]["stage"] == "sales_qualified"


def test_metrics_and_csv(client):
    run_id = client.post("/leads", json=HOT_LEAD).json()["id"]
    client.post(f"/runs/{run_id}/approve")
    client.post("/leads", json=COLD_LEAD)
    m = client.get("/api/metrics").json()
    assert m["total"] == 2 and m["completed"] == 1 and m["waiting"] == 1 and m["error_rate"] == 0
    csv = client.get("/runs.csv").text.splitlines()
    assert csv[0].startswith("id,created_at,status") and len(csv) == 3


def test_validation_rejects_bad_lead(client):
    assert client.post("/leads", json={"name": "x", "email": "not-an-email", "message": "hi"}).status_code == 422


def test_dashboard_and_health(client):
    assert "Lead desk" in client.get("/").text
    assert client.get("/static/fonts/ibm-plex-sans-latin-400-normal.woff2").status_code == 200
    assert client.get("/health").json()["llm_mode"] == "mock"
    assert client.get("/api/crm").json()["contacts"]


def test_qualify_endpoint_for_n8n(client):
    run = client.post("/qualify", json=HOT_LEAD).json()
    assert run["status"] == "awaiting_approval"
    assert "*Score:* HOT" in run["slack_text"]


# ------------------------------------------------------------------ Slack
def _signed(secret: str, body: str, ts: str | None = None):
    ts = ts or str(int(time.time()))
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{body}".encode(), hashlib.sha256).hexdigest()
    return {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig, "Content-Type": "application/x-www-form-urlencoded"}


def test_signature_verification():
    body = b"payload=abc"
    headers = _signed("s3cret", body.decode())
    assert verify_signature("s3cret", headers["X-Slack-Request-Timestamp"], body, headers["X-Slack-Signature"])
    assert not verify_signature("wrong", headers["X-Slack-Request-Timestamp"], body, headers["X-Slack-Signature"])
    old = _signed("s3cret", body.decode(), ts=str(int(time.time()) - 600))
    assert not verify_signature("s3cret", old["X-Slack-Request-Timestamp"], body, old["X-Slack-Signature"])


def test_slack_button_flow(env, slack_api, monkeypatch):
    client = make_client(env, slack_api, slack_on=True, monkeypatch=monkeypatch)
    run = client.post("/leads", json=HOT_LEAD).json()
    post = next(b for u, b in slack_api.calls if u.endswith("chat.postMessage"))
    buttons = next(b for b in post["blocks"] if b["type"] == "actions")["elements"]
    assert [b["action_id"] for b in buttons] == ["approve", "reject"]

    payload = {"type": "block_actions", "user": {"username": "abdullah"}, "actions": [{"action_id": "approve", "value": run["id"]}]}
    body = urlencode({"payload": json.dumps(payload)})

    assert client.post("/slack/interactions", content=body, headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 401

    res = client.post("/slack/interactions", content=body, headers=_signed("test-secret", body))
    assert res.status_code == 200
    run = client.get(f"/api/runs/{run['id']}").json()
    assert run["status"] == "completed" and run["decided_by"] == "@abdullah"
    update = next(b for u, b in slack_api.calls if u.endswith("chat.update"))
    assert "Approved by @abdullah" in update["text"]
