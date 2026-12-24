# n8n version of the flow

```
Webhook (POST /webhook/new-lead)
  → Config (agent_url)
  → HTTP: POST {agent_url}/qualify            Claude scores the lead + drafts the email
  → Slack: send and wait for approval         Approve & send / Reject buttons in #lead-approvals
  → IF approved
      yes → HTTP: POST /runs/{id}/approve     email sent, Claude agent updates CRM via MCP tools
            → IF status == completed, else Stop and Error  → error workflow → Slack #alerts
      no  → HTTP: POST /runs/{id}/reject
```

Tested on n8n 2.50 by importing both files and running the webhook end to end against the agent service, with the Slack step stubbed: a completed run, and a forced CRM outage that fails the execution with the run's error message.

## Setup
1. Run n8n: `docker run -it --rm -p 5678:5678 -v n8n_data:/home/node/.n8n n8nio/n8n` (or `npx n8n` with Node 24+).
2. Run the agent service: `uvicorn agent.service:create_app --factory --port 8000`.
3. **Import** both JSON files (Workflows → ⋯ → Import from file).
4. In **Config**, set `agent_url`:
   - n8n in Docker on the same machine: `http://host.docker.internal:8000`
   - n8n Cloud: a public tunnel URL (`ngrok http 8000`)
5. Open **Slack: approve?** and **Slack #alerts**, create a Slack credential (bot token with `chat:write`; invite the bot to `#lead-approvals` and `#alerts`).
6. In the main workflow, go to **Settings → Error workflow** and pick **Lead pipeline: error alert**.
7. Publish/activate the main workflow. Then send a lead:
   ```bash
   python scripts/send_test_lead.py hot --url http://localhost:5678/webhook/new-lead
   ```

The Slack approval buttons open an n8n page, so the person approving must be able to reach your n8n URL in their browser.
