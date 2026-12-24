"""Common interface every CRM backend implements.

The MCP server only talks to this interface, so swapping HubSpot for
GoHighLevel, Pipedrive or a mock database means writing one new class.
"""

from __future__ import annotations

from typing import Literal, Protocol, TypedDict

Stage = Literal[
    "lead",
    "marketing_qualified",
    "sales_qualified",
    "opportunity",
    "customer",
    "disqualified",
]
STAGES: tuple[str, ...] = Stage.__args__  # type: ignore[attr-defined]


class CRMError(Exception):
    """Raised when the CRM rejects a request or is unreachable."""


class Contact(TypedDict, total=False):
    id: str
    email: str
    first_name: str
    last_name: str
    company: str
    phone: str
    stage: str


class CRMBackend(Protocol):
    name: str

    def find_contacts(self, query: str, limit: int = 5) -> list[Contact]: ...

    def create_contact(
        self,
        email: str,
        first_name: str = "",
        last_name: str = "",
        company: str = "",
        phone: str = "",
    ) -> Contact: ...

    def update_stage(self, contact_id: str, stage: str) -> Contact: ...

    def add_note(self, contact_id: str, body: str) -> dict: ...

    def create_task(self, contact_id: str, title: str, body: str = "", due_in_days: int = 1) -> dict: ...
