"""The list of tools the agent can use, and one place that runs them safely."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mra.models import ToolResult
from mra.sources.http import SourceError
from mra.tools import announcements, company, filings, market, news
from mra.tools.context import ToolContext

_MODULES = (company, announcements, news, market, filings)

# Sent to the model as the `tools` parameter. The order is fixed so that the
# request prefix stays identical between calls (this matters for prompt caching).
TOOL_DEFINITIONS: list[dict[str, Any]] = [m.DEFINITION for m in _MODULES]

_RUNNERS: dict[str, Callable[..., ToolResult]] = {m.DEFINITION["name"]: m.run for m in _MODULES}


def run_tool(ctx: ToolContext, name: str, tool_input: dict[str, Any]) -> ToolResult:
    """Run one tool. Never raises: every failure becomes an error result for the model."""
    runner = _RUNNERS.get(name)
    if runner is None:
        return ToolResult(summary=f"There is no tool named '{name}'.", is_error=True)
    try:
        return runner(ctx, **tool_input)
    except TypeError as exc:
        return ToolResult(summary=f"Wrong input for {name}: {exc}", is_error=True)
    except SourceError as exc:
        return ToolResult(
            summary=f"{name} could not get its data: {exc}. Try another tool or tell the user.",
            is_error=True,
        )
    except Exception as exc:  # noqa: BLE001 - a tool bug must not crash the agent run
        return ToolResult(
            summary=f"{name} failed unexpectedly ({exc.__class__.__name__}).", is_error=True
        )
