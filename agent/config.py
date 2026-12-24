"""All settings come from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-6"))
    # Prices are per million tokens. Check https://www.anthropic.com/pricing and set them for your model.
    input_usd_per_mtok: float = field(default_factory=lambda: _f("CLAUDE_INPUT_USD_PER_MTOK", 3.0))
    output_usd_per_mtok: float = field(default_factory=lambda: _f("CLAUDE_OUTPUT_USD_PER_MTOK", 15.0))

    mcp_server_url: str = field(default_factory=lambda: os.getenv("MCP_SERVER_URL", ""))
    runlog_path: str = field(default_factory=lambda: os.getenv("RUNLOG_PATH", "data/runs.sqlite"))

    slack_bot_token: str = field(default_factory=lambda: os.getenv("SLACK_BOT_TOKEN", ""))
    slack_signing_secret: str = field(default_factory=lambda: os.getenv("SLACK_SIGNING_SECRET", ""))
    slack_approval_channel: str = field(default_factory=lambda: os.getenv("SLACK_APPROVAL_CHANNEL", ""))
    slack_alert_webhook_url: str = field(default_factory=lambda: os.getenv("SLACK_ALERT_WEBHOOK_URL", ""))

    public_base_url: str = field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "http://localhost:8000"))

    @property
    def llm_mode(self) -> str:
        """'claude' when an API key is set, otherwise a deterministic offline mock."""
        forced = os.getenv("LLM_MODE", "").lower()
        if forced in {"mock", "claude"}:
            return forced
        return "claude" if self.anthropic_api_key else "mock"

    @property
    def slack_enabled(self) -> bool:
        return bool(self.slack_bot_token and self.slack_approval_channel)

    def cost_usd(self, input_tokens: int, output_tokens: int) -> float:
        if self.llm_mode == "mock":
            return 0.0
        return round(
            input_tokens / 1e6 * self.input_usd_per_mtok + output_tokens / 1e6 * self.output_usd_per_mtok, 6
        )
