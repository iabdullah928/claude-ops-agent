# Case study: Claude operations agent

> Own demo project built by Muhammad Abdullah. Not client work.

A new lead is qualified and answered in 3.4 seconds, a person approves the reply in Slack, and a Claude agent updates HubSpot through an MCP server with no duplicate contacts.

▶️ [Demo video (60 s)](docs/demo.mp4)

## Problem
Small teams lose inbound leads between the web form, the inbox and the CRM: replies go out late, and CRM records are skipped or duplicated. Fully automatic replies are risky, so a person needs to stay in the loop without doing the typing.

## What I built
1. A webhook receives the lead (web form, Zapier, Make or n8n)
2. Claude scores it hot, warm or cold with a reason, recommends a CRM stage, drafts the reply and a next task
3. A Slack card shows all of that with Approve and Reject; double clicks and retried callbacks cannot send twice
4. On approval the email is sent (or saved to an outbox in demo mode) and a Claude agent calls five CRM tools on an MCP server: find contact, create contact only if new, update stage, add note, create task
5. Every step is logged with time, tokens and cost; failures alert Slack and can be retried without emailing the lead twice

## Results
Live run on 24 Dec 2026 with `claude-sonnet-5-6`, real HubSpot (free CRM) and Slack: 8 leads, 6 approved, 2 rejected.

| Measure | Result |
|---|---|
| Time to qualify and draft the reply | 3.4 s |
| CRM update after approval (about 5 MCP calls) | 13.7 s |
| Claude cost per approved lead | $0.063 |
| Claude cost per rejected lead | $0.009 |
| Errors after setup | 0 of 8 |
| Duplicate HubSpot contacts after sending the same leads twice | 0 |

![Lead desk](docs/dashboard.png)
