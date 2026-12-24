# Claude Ops Agent: lead qualification with human approval and CRM updates over MCP

A new lead comes in. **Claude** qualifies it and drafts a follow-up. A human taps **Approve** in **Slack**. Then a Claude agent updates the CRM through a custom **MCP server**: contact, stage, note and task. Every step is logged with timing and cost, and any failure is posted to a Slack alerts channel and can be retried.

> Own demo project built by Muhammad Abdullah. Not client work.

## Demo
▶️ **Loom (3 min):** _add link after recording_

🎬 **Demo video:** [docs/demo.mp4](docs/demo.mp4) · **Case study:** [CASE_STUDY.md](CASE_STUDY.md)

![Architecture](docs/architecture.png)

![Dashboard](docs/dashboard.png)
*Dashboard in offline mock mode: one completed run, one waiting for approval, one rejected, one failed during a simulated CRM outage (with Retry).*

## What it does
- **Webhook intake:** `POST /leads` from a web form, Zapier, Make or n8n
- **Claude qualification:** hot / warm / cold, a reason, a recommended stage, a drafted email and a next task, returned as strict JSON through a tool call (retried once if the model answers in prose)
- **Human-in-the-loop approval:** a Slack message with Approve / Reject buttons. **Nothing is sent until someone approves.** Double clicks and retried callbacks can't send twice (atomic status claim).
- **CRM updates through MCP:** after approval a Claude agent discovers the CRM tools from the MCP server and calls them: `find_contact → create_contact (only if new) → update_stage → add_note → create_task`
- **Logging and alerts:** every step's status, duration, tokens and cost go into a run log. Failures post to `#alerts` and say whether the email was already sent. **Retry** re-runs only the failed part (the lead is never emailed twice).
- **Email:** `EMAIL_MODE=outbox` (default) saves each approved email to `data/outbox/` so a demo never emails a real person; `EMAIL_MODE=smtp` sends through any SMTP server
- **Lead desk dashboard:** approval queue with filters, a pipeline track per lead, Claude's assessment, the drafted email as it will be sent, every MCP tool call with its arguments, the run log with tokens and cost, approve/reject/retry, metrics, CSV export; works on a phone
- **n8n version:** the same flow as an importable n8n workflow, using n8n's built-in Slack "send and wait for approval" node

## Stack
Python 3.11+ · Claude Messages API (tool use, plain httpx client, no compiled deps) · MCP Python SDK v2 (Streamable HTTP + stdio) · FastAPI · Slack Block Kit + signed interactivity · HubSpot CRM v3 API · SQLite · n8n

```
crm_mcp/server.py              MCP server: 5 CRM tools (stdio or HTTP)
crm_mcp/backends/hubspot.py    HubSpot free CRM (contacts, lifecycle stage, notes, tasks)
crm_mcp/backends/mock.py       local SQLite CRM, so the demo runs with no accounts
agent/qualify.py               Claude: score + draft (structured output)
agent/executor.py              Claude agent loop: calls MCP tools after approval
agent/pipeline.py              intake → approval gate → email → CRM, with logging/alerts/retry
agent/slack.py                 approval message, signature check, alerts
agent/service.py               FastAPI endpoints + dashboard
n8n/                           importable n8n workflows (main flow + error alerts)
tests/                         25 tests: end-to-end, outage + recovery, Slack signing, HubSpot payloads, Claude HTTP client
```

## Run it locally (5 minutes, no accounts needed)
```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # works as-is in offline mock mode
pytest                                                # 25 tests

uvicorn agent.service:create_app --factory --port 8000
# open http://localhost:8000, then in another terminal:
python scripts/send_test_lead.py all
```
Approve or reject from the dashboard. Without `ANTHROPIC_API_KEY` the app uses a clearly labelled **offline mock** in place of Claude. Add the key to `.env` for real Claude results and real cost numbers.

### Run the MCP server as its own process
```bash
python -m crm_mcp.server --http --port 8765           # http://127.0.0.1:8765/mcp
# in .env:  MCP_SERVER_URL=http://127.0.0.1:8765/mcp
```
The same server also works in **Claude Desktop / Claude Code** over stdio: see [`docs/claude_desktop_config.example.json`](docs/claude_desktop_config.example.json). Then ask Claude: *"Find the contact at Bright Dental and add a note that they renewed."*

### Use real HubSpot
1. Create a free HubSpot account. Go to **Settings → Integrations → Private Apps** and create an app with scopes `crm.objects.contacts.read` and `crm.objects.contacts.write`.
2. In `.env`: `CRM_BACKEND=hubspot` and `HUBSPOT_TOKEN=pat-...`

### Turn on Slack approvals
1. At https://api.slack.com/apps, **Create New App → From scratch**.
2. **OAuth & Permissions**: add the bot scope `chat:write`, install the app to the workspace, and copy the **Bot User OAuth Token** into `SLACK_BOT_TOKEN`. Invite the bot to `#lead-approvals`.
3. **Basic Information**: copy the **Signing Secret** into `SLACK_SIGNING_SECRET`.
4. Expose the service publicly (`ngrok http 8000` or `cloudflared tunnel --url http://localhost:8000`). Under **Interactivity & Shortcuts**, turn it on and set the Request URL to `https://<your-tunnel>/slack/interactions`.
5. **Incoming Webhooks**: add one for `#alerts` and copy it into `SLACK_ALERT_WEBHOOK_URL`.

### n8n version
Import `n8n/lead-approval-workflow.json` and `n8n/error-alert-workflow.json`. Set the `AGENT_URL` variable or edit the two HTTP nodes, connect your Slack credential, and set the main workflow's error workflow to "Lead pipeline: error alert". See [`n8n/README.md`](n8n/README.md).

## Show a failure (for the demo)
With the mock CRM:
```bash
touch data/CRM_DOWN        # CRM "goes down"
#   approve a lead → run fails → Slack #alerts says the email WAS sent and the CRM update failed
rm data/CRM_DOWN           # CRM back
#   press Retry on the dashboard → CRM updated, email not re-sent
```
With HubSpot: set a wrong `HUBSPOT_TOKEN` and you get a real `401` alert.

## Results
Live run on 24 Dec 2026 with `claude-sonnet-5-6`, real HubSpot (free CRM) and Slack: the 4 sample leads sent twice (8 leads; 6 approved, 2 rejected).

| Metric | Value |
|---|---|
| Avg time to qualify + draft the email | **3.4 s** |
| Avg time for the CRM update after approval (Claude agent, ~5 MCP tool calls) | **13.7 s** |
| Avg Claude cost per approved lead (qualify + CRM agent) | **$0.063** |
| Cost of a rejected lead (qualify only) | $0.009 |
| Errors after setup | **0 / 8** |
| Duplicate HubSpot contacts after sending the same leads twice | **0** (3 contacts; the second round found and updated them) |

The two errors in the run log came before setup was finished, and both were caught, logged and alerted to `#alerts` as designed: the model rejected a forced `tool_choice` (now `auto`, with a retry), and the bot wasn't a member of `#lead-approvals` yet.
