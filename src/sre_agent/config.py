from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    """Agent settings, all overridable via environment variables."""

    model: str = os.getenv("SRE_AGENT_MODEL", "gpt-4.1")
    max_steps: int = int(os.getenv("SRE_AGENT_MAX_STEPS", "12"))
    max_tool_output_chars: int = int(os.getenv("SRE_AGENT_MAX_TOOL_CHARS", "30000"))

    @property
    def api_key(self) -> str | None:
        return os.getenv("OPENAI_API_KEY")
