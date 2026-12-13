from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Anchor paths to project root so config files resolve reliably from any working directory
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
PROMPTS_DIR = CONFIG_DIR / "prompts"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Execution mode and persistence paths
    app_mode: Literal["mock", "live"] = "mock"
    runtime_dir: Path = PROJECT_ROOT / ".runtime"
    db_path: Path = PROJECT_ROOT / ".runtime" / "aegis.db"

    # Model provider credentials and endpoints
    anthropic_api_key: str = ""
    anthropic_base_url: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""
    ollama_base_url: str = ""

    # harness parameters
    default_max_tokens: int = 8192
    bash_timeout_seconds: int = 120
    context_compact_threshold_tokens: int = 40000
    max_file_read_lines: int = 500
    max_glob_results: int = 200

    # parallel workflow parameters
    workflow_concurrency: int = 4
    workflow_max_schema_retries: int = 3

    # goal loop gatekeeper parameters
    stop_hook_block_cap: int = 8
    max_turns: int = 0
    transcript_max_chars: int = 24000

    # Sandbox command blocklist and human-approval triggers (from s15/s17)
    deny_commands: list[str] = Field(
        default_factory=lambda: [
            "rm -rf /",
            "rm -rf /*",
            "sudo ",
            "mkfs",
            "dd if=",
            ":(){:|:&};:",
            "shutdown",
            "reboot",
        ]
    )
    confirm_commands: list[str] = Field(
        default_factory=lambda: [
            "rm ",
            "del ",
            "rmdir ",
            "git push --force",
            "git reset --hard",
        ]
    )

    def ensure_runtime_dirs(self) -> None:
        """Create local runtime and SQLite storage directories if missing."""
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton settings instance."""
    s = Settings()
    s.ensure_runtime_dirs()
    return s


@lru_cache(maxsize=1)
def load_routing_config() -> dict[str, Any]:
    """Load role-based model routing rules from config/routing.yaml."""
    routing_file = CONFIG_DIR / "routing.yaml"
    with routing_file.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_prompt(name: str) -> str:
    """Load an externalized Markdown prompt template from config/prompts/."""
    prompt_path = PROMPTS_DIR / f"{name}.md"
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt template not found: {prompt_path}")
    return prompt_path.read_text(encoding="utf-8").strip()