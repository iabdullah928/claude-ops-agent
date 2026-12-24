"""HubSpot CRM backend (free CRM works) using the CRM v3 REST API.

Auth: create a Private App in HubSpot (Settings > Integrations > Private Apps)
with scopes crm.objects.contacts.read and crm.objects.contacts.write, then set
HUBSPOT_TOKEN in .env. Notes and tasks are associated to the contact.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import httpx

from .base import STAGES, Contact, CRMError

API = "https://api.hubapi.com"

# Our stage names -> HubSpot's built-in `lifecyclestage` values.
STAGE_TO_HUBSPOT = {
    "lead": "lead",
    "marketing_qualified": "marketingqualifiedlead",
    "sales_qualified": "salesqualifiedlead",
    "opportunity": "opportunity",
    "customer": "customer",
    "disqualified": "other",
}
HUBSPOT_TO_STAGE = {v: k for k, v in STAGE_TO_HUBSPOT.items()}

# HubSpot-defined association type ids
NOTE_TO_CONTACT = 202
TASK_TO_CONTACT = 204

CONTACT_PROPS = ["email", "firstname", "lastname", "company", "phone", "lifecyclestage"]


def _to_contact(obj: dict) -> Contact:
    p = obj.get("properties", {})
    return {
        "id": str(obj["id"]),
        "email": p.get("email") or "",
        "first_name": p.get("firstname") or "",
        "last_name": p.get("lastname") or "",
        "company": p.get("company") or "",
        "phone": p.get("phone") or "",
        "stage": HUBSPOT_TO_STAGE.get(p.get("lifecyclestage") or "", p.get("lifecyclestage") or ""),
    }


class HubSpotCRM:
    name = "hubspot"

    def __init__(self, token: str | None = None, client: httpx.Client | None = None):
        token = token or os.getenv("HUBSPOT_TOKEN", "")
        if not token and client is None:
            raise CRMError("HUBSPOT_TOKEN is not set")
        self.http = client or httpx.Client(
            base_url=API,
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            res = self.http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise CRMError(f"HubSpot unreachable: {exc}") from exc
        if res.status_code >= 400:
            try:
                message = res.json().get("message", res.text)
            except ValueError:
                message = res.text
            raise CRMError(f"HubSpot {res.status_code}: {message}")
        return res.json() if res.content else {}

    def find_contacts(self, query: str, limit: int = 5) -> list[Contact]:
        query = query.strip()
        if "@" in query:
            body = {
                "filterGroups": [{"filters": [{"propertyName": "email", "operator": "EQ", "value": query.lower()}]}],
                "properties": CONTACT_PROPS,
                "limit": limit,
            }
        else:
            body = {"query": query, "properties": CONTACT_PROPS, "limit": limit}
        data = self._request("POST", "/crm/v3/objects/contacts/search", json=body)
        return [_to_contact(o) for o in data.get("results", [])]

    def create_contact(self, email, first_name="", last_name="", company="", phone="") -> Contact:
        props = {
            "email": email.strip().lower(),
            "firstname": first_name,
            "lastname": last_name,
            "company": company,
            "phone": phone,
            "lifecyclestage": "lead",
        }
        data = self._request(
            "POST", "/crm/v3/objects/contacts", json={"properties": {k: v for k, v in props.items() if v}}
        )
        return _to_contact(data)

    def update_stage(self, contact_id: str, stage: str) -> Contact:
        if stage not in STAGES:
            raise CRMError(f"Unknown stage '{stage}'. Use one of: {', '.join(STAGES)}")
        data = self._request(
            "PATCH",
            f"/crm/v3/objects/contacts/{contact_id}",
            json={"properties": {"lifecyclestage": STAGE_TO_HUBSPOT[stage]}},
        )
        return _to_contact(data)

    def add_note(self, contact_id: str, body: str) -> dict:
        payload = {
            "properties": {
                "hs_note_body": body,
                "hs_timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            },
            "associations": [
                {
                    "to": {"id": contact_id},
                    "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": NOTE_TO_CONTACT}],
                }
            ],
        }
        data = self._request("POST", "/crm/v3/objects/notes", json=payload)
        return {"id": str(data.get("id")), "contact_id": contact_id, "body": body}

    def create_task(self, contact_id: str, title: str, body: str = "", due_in_days: int = 1) -> dict:
        due = datetime.now(timezone.utc) + timedelta(days=max(0, int(due_in_days)))
        payload = {
            "properties": {
                "hs_task_subject": title,
                "hs_task_body": body,
                "hs_task_status": "NOT_STARTED",
                "hs_task_priority": "MEDIUM",
                "hs_timestamp": due.isoformat(timespec="milliseconds"),
            },
            "associations": [
                {
                    "to": {"id": contact_id},
                    "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": TASK_TO_CONTACT}],
                }
            ],
        }
        data = self._request("POST", "/crm/v3/objects/tasks", json=payload)
        return {"id": str(data.get("id")), "contact_id": contact_id, "title": title, "due_date": due.date().isoformat()}
