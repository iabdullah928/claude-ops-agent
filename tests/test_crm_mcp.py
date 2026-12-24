import json

import httpx
import pytest
from mcp import Client

from crm_mcp.backends.base import CRMError
from crm_mcp.backends.hubspot import HubSpotCRM
from crm_mcp.backends.mock import MockCRM
from crm_mcp.server import build_server


@pytest.fixture
def crm(env):
    return MockCRM()


def test_mock_crm_crud(crm):
    c = crm.create_contact("New@Acme.io", "New", "Person", "Acme")
    assert c["email"] == "new@acme.io" and c["stage"] == "lead"
    assert crm.find_contacts("acme")[0]["id"] == c["id"]
    assert crm.update_stage(c["id"], "sales_qualified")["stage"] == "sales_qualified"
    crm.add_note(c["id"], "hello")
    task = crm.create_task(c["id"], "Call", due_in_days=2)
    snap = crm.snapshot()
    assert len(snap["notes"]) == 1 and snap["tasks"][0]["id"] == task["id"]


def test_mock_crm_rejects_duplicates_and_bad_stage(crm):
    with pytest.raises(CRMError, match="already exists"):
        crm.create_contact("sara@brightdental.com")
    with pytest.raises(CRMError, match="Unknown stage"):
        crm.update_stage(crm.find_contacts("sara")[0]["id"], "vip")


def test_outage_flag(crm, env):
    (env / "CRM_DOWN").touch()
    with pytest.raises(CRMError, match="unavailable"):
        crm.find_contacts("x")


async def test_mcp_server_exposes_tools(crm):
    async with Client(build_server(crm)) as mcp:
        names = {t.name for t in (await mcp.list_tools()).tools}
        assert names == {"find_contact", "create_contact", "update_stage", "add_note", "create_task"}

        res = await mcp.call_tool("find_contact", {"query": "sara@brightdental.com"})
        assert not res.is_error
        assert json.loads(res.content[0].text)["matches"][0]["company"] == "Bright Dental"


async def test_mcp_errors_reach_the_model_with_a_reason(crm):
    async with Client(build_server(crm)) as mcp:
        res = await mcp.call_tool("add_note", {"contact_id": "missing", "body": "x"})
        assert res.is_error
        assert "not found" in res.content[0].text

        res = await mcp.call_tool("update_stage", {"contact_id": "x", "stage": "vip"})
        assert res.is_error  # schema validation


# ---------------------------------------------------------------- HubSpot
def hubspot_with(handler):
    return HubSpotCRM(client=httpx.Client(base_url="https://api.hubapi.com", transport=httpx.MockTransport(handler)))


def test_hubspot_search_by_email_uses_filter():
    seen = {}

    def handler(req):
        seen["path"], seen["body"] = req.url.path, json.loads(req.content)
        return httpx.Response(200, json={"results": [{"id": "51", "properties": {"email": "a@b.co", "firstname": "A", "lifecyclestage": "salesqualifiedlead"}}]})

    out = hubspot_with(handler).find_contacts("A@B.co")
    assert seen["path"] == "/crm/v3/objects/contacts/search"
    assert seen["body"]["filterGroups"][0]["filters"][0] == {"propertyName": "email", "operator": "EQ", "value": "a@b.co"}
    assert out == [{"id": "51", "email": "a@b.co", "first_name": "A", "last_name": "", "company": "", "phone": "", "stage": "sales_qualified"}]


def test_hubspot_note_and_task_are_associated_to_contact():
    bodies = {}

    def handler(req):
        bodies[req.url.path] = json.loads(req.content)
        return httpx.Response(201, json={"id": "900"})

    hs = hubspot_with(handler)
    hs.add_note("51", "Qualified: hot")
    hs.create_task("51", "Book call", due_in_days=1)
    note, task = bodies["/crm/v3/objects/notes"], bodies["/crm/v3/objects/tasks"]
    assert note["associations"][0]["to"]["id"] == "51"
    assert note["associations"][0]["types"][0]["associationTypeId"] == 202
    assert task["associations"][0]["types"][0]["associationTypeId"] == 204
    assert task["properties"]["hs_task_subject"] == "Book call"


def test_hubspot_stage_mapping_and_errors():
    def handler(req):
        if req.method == "PATCH":
            assert json.loads(req.content) == {"properties": {"lifecyclestage": "other"}}
            return httpx.Response(401, json={"message": "Authentication credentials not found"})
        return httpx.Response(500)

    with pytest.raises(CRMError, match="401: Authentication"):
        hubspot_with(handler).update_stage("51", "disqualified")
