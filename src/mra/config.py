"""Settings, read once from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATABASE_URL = "postgresql://mra:mra@localhost:5433/mra"
DEFAULT_USER_AGENT = "market-research-agent/0.1 (educational project)"
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "medium"
DEFAULT_RUN_BUDGET_USD = 0.50
EFFORT_LEVELS = ("low", "medium", "high")


def parse_env_file(text: str) -> dict[str, str]:
    """Read KEY=VALUE lines. Blank lines, comments and keys with no value are skipped."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value:
            values[key] = value
    return values


def load_env_file(path: Path | None = None) -> Path | None:
    """Copy values from a `.env` file into the environment. Returns the file used, if any.

    Variables already set in the environment win over the file. Values are never printed.
    """
    candidates = [path] if path else [Path.cwd() / ".env", Path(__file__).parents[2] / ".env"]
    for candidate in candidates:
        if candidate.is_file():
            for key, value in parse_env_file(candidate.read_text(encoding="utf-8")).items():
                os.environ.setdefault(key, value)
            return candidate
    return None


@dataclass(frozen=True)
class Settings:
    database_url: str
    user_agent: str
    model: str
    effort: str
    run_budget_usd: float  # hard stop for one question
    gnews_api_key: str | None = None  # optional; without it news comes from GDELT


PROJECT_ROOT = Path(__file__).parents[2]


def get_settings() -> Settings:
    effort = os.environ.get("MRA_EFFORT", DEFAULT_EFFORT)
    if effort not in EFFORT_LEVELS:
        raise SystemExit(f"MRA_EFFORT must be one of {', '.join(EFFORT_LEVELS)}; got '{effort}'")
    return Settings(
        database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
        user_agent=os.environ.get("MRA_USER_AGENT", DEFAULT_USER_AGENT),
        model=os.environ.get("MRA_MODEL", DEFAULT_MODEL),
        effort=effort,
        run_budget_usd=float(os.environ.get("MRA_RUN_BUDGET_USD", DEFAULT_RUN_BUDGET_USD)),
        gnews_api_key=os.environ.get("GNEWS_API_KEY") or None,
    )
