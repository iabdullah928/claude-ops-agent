"""Send a sample lead to the running service.

    python scripts/send_test_lead.py hot            # to http://localhost:8000/leads
    python scripts/send_test_lead.py warm --url https://your-n8n/webhook/new-lead
    python scripts/send_test_lead.py all
"""

import argparse
import json
import sys

import httpx

LEADS = {
    "hot": {
        "name": "Ayesha Malik",
        "email": "ayesha@greenleafclinics.com",
        "company": "Greenleaf Clinics",
        "phone": "+92 300 1234567",
        "message": "We run 4 clinics and get about 200 enquiries a month. Follow-up and CRM updates are all manual "
                   "and leads go cold. We'd like to automate this. Budget around $3k, hoping to start next month.",
        "source": "website form",
    },
    "warm": {
        "name": "Daniel Ortiz",
        "email": "daniel@ortizroofing.com",
        "company": "Ortiz Roofing",
        "message": "Saw your post about AI follow-ups. We use HubSpot. Could something like that work for us?",
        "source": "linkedin",
    },
    "cold": {
        "name": "Sam",
        "email": "sam.dev99@gmail.com",
        "message": "Hi, are you hiring interns? I can send my resume.",
        "source": "website form",
    },
    "existing": {
        "name": "Mike Reed",
        "email": "mike@northwindlogistics.com",
        "company": "Northwind Logistics",
        "message": "Following up on our chat. We'd like to automate dispatch updates to customers. Budget approved, want to start in 2 weeks.",
        "source": "email",
    },
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=[*LEADS, "all"])
    ap.add_argument("--url", default="http://localhost:8000/leads")
    args = ap.parse_args()
    for kind in LEADS if args.kind == "all" else [args.kind]:
        res = httpx.post(args.url, json=LEADS[kind], timeout=120)
        try:
            data = res.json()
        except ValueError:
            print(res.status_code, res.text)
            continue
        q = data.get("qualification") or {}
        print(f"{kind:9} -> HTTP {res.status_code} run={data.get('id')} status={data.get('status')} score={q.get('score')}")
        if res.status_code >= 400 or data.get("error"):
            print(json.dumps(data, indent=2)[:1500])
            sys.exit(1)


if __name__ == "__main__":
    main()
