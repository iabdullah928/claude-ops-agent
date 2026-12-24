import os

from .base import STAGES, CRMBackend, CRMError


def get_backend(name: str | None = None) -> CRMBackend:
    """Pick the CRM from CRM_BACKEND (mock | hubspot)."""
    name = (name or os.getenv("CRM_BACKEND", "mock")).lower()
    if name == "mock":
        from .mock import MockCRM

        return MockCRM()
    if name == "hubspot":
        from .hubspot import HubSpotCRM

        return HubSpotCRM()
    raise CRMError(f"Unknown CRM_BACKEND '{name}' (use mock or hubspot)")


__all__ = ["CRMBackend", "CRMError", "STAGES", "get_backend"]
