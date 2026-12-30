"""Settings, read from the environment (and a .env file if present)."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    model: str = os.getenv("SRE_AGENT_MODEL", "gpt-4.1")
    max_steps: int = int(os.getenv("SRE_AGENT_MAX_STEPS", "10"))
    server_path: Path = Path(__file__).parent / "mcp_server" / "server.py"


settings = Settings()
