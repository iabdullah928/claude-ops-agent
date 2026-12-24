"""CRM MCP server.

Exposes five CRM tools over the Model Context Protocol so any MCP client
(Claude Desktop, Claude Code, n8n's MCP Client node, or this repo's agent)
can work with the CRM.

Run it:
    python -m crm_mcp.server                     # stdio (Claude Desktop / Claude Code)
    python -m crm_mcp.server --http --port 8765  # Streamable HTTP at http://127.0.0.1:8765/mcp
"""

from __future__ import annotations

import argparse
from typing import Annotated, Literal

from dotenv import load_dotenv
from pydantic import Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .backends import CRMBackend, CRMError, get_backend

StageArg = Literal["lead", "marketing_qualified", "sales_qualified", "opportunity", "customer", "disqualified"]


def _safe(fn, *args):
    """Turn CRM errors into ToolErrors so the model sees the real reason
    (e.g. 'contact not found') and can recover, instead of a generic crash."""
    try:
        return fn(*args)
    except CRMError as exc:
        raise ToolError(str(exc)) from exc


def build_server(backend: CRMBackend | None = None) -> MCPServer:
    crm = backend or get_backend()
    mcp = MCPServer(
        name="crm",
        version="1.0.0",
        instructions=(
            "Tools for a sales CRM. Always look a contact up with find_contact before creating one, "
            "so you never create duplicates. Contact ids come from find_contact or create_contact."
        ),
    )

    @mcp.tool(description="Search contacts by email, name or company. Returns up to `limit` matches.")
    def find_contact(
        query: Annotated[str, Field(description="Email address, full or partial name, or company")],
        limit: Annotated[int, Field(ge=1, le=20)] = 5,
    ) -> dict:
        return {"backend": crm.name, "matches": _safe(crm.find_contacts, query, limit)}

    @mcp.tool(description="Create a new contact. Fails if the email already exists, so call find_contact first.")
    def create_contact(
        email: str,
        first_name: str = "",
        last_name: str = "",
        company: str = "",
        phone: str = "",
    ) -> dict:
        return _safe(crm.create_contact, email, first_name, last_name, company, phone)

    @mcp.tool(description="Move a contact to a pipeline stage.")
    def update_stage(contact_id: str, stage: StageArg) -> dict:
        return _safe(crm.update_stage, contact_id, stage)

    @mcp.tool(description="Attach a note to a contact's timeline, e.g. a qualification summary or a copy of an email sent.")
    def add_note(contact_id: str, body: Annotated[str, Field(min_length=1, max_length=5000)]) -> dict:
        return _safe(crm.add_note, contact_id, body)

    @mcp.tool(description="Create a follow-up task for the sales rep, due in N days.")
    def create_task(
        contact_id: str,
        title: Annotated[str, Field(min_length=1, max_length=200)],
        body: str = "",
        due_in_days: Annotated[int, Field(ge=0, le=60)] = 1,
    ) -> dict:
        return _safe(crm.create_task, contact_id, title, body, due_in_days)

    return mcp


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="CRM MCP server")
    parser.add_argument("--http", action="store_true", help="serve Streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    server = build_server()
    if args.http:
        server.run("streamable-http", host=args.host, port=args.port)
    else:
        server.run("stdio")


if __name__ == "__main__":
    main()
