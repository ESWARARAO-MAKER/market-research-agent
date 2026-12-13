"""A tool server for Claude Desktop, using the Model Context Protocol (MCP) over stdin/stdout.

Claude Desktop starts this program and then calls the same five read-only tools the dashboard
agent uses. The model runs inside Claude Desktop, on the user's Claude plan, so this server
never calls the Anthropic API and cannot count those tokens.

Nothing here may print to stdout: stdout carries the protocol itself.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import mcp.types as types
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server

from mra.tools.context import ToolContext
from mra.tools.registry import TOOL_DEFINITIONS, run_tool

INSTRUCTIONS = (
    "Tools for facts about NSE-listed Indian companies from public sources: exchange "
    "announcements, news headlines, end-of-day prices and annual reports. Each result line "
    "starts with a source id such as [S3]; cite those ids after every factual sentence and never "
    "state a fact that no result supports. Do not give investment advice."
)


class ToolServer:
    """Runs tools one at a time and numbers sources so ids never repeat during a session."""

    def __init__(self, ctx: ToolContext) -> None:
        self._ctx = ctx
        self._lock = threading.Lock()  # the database connection is not shared between threads
        self._next_id = 1

    def list_tools(self) -> list[types.Tool]:
        return [
            types.Tool(name=d["name"], description=d["description"], inputSchema=d["input_schema"])
            for d in TOOL_DEFINITIONS
        ]

    def call(self, name: str, arguments: dict[str, Any] | None) -> types.CallToolResult:
        with self._lock:
            result = run_tool(self._ctx, name, dict(arguments or {}))
            text, sources = result.render(first_id=self._next_id)
            self._next_id += len(sources)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=text)], isError=result.is_error
        )


def build_server(ctx: ToolContext) -> Server:
    tools = ToolServer(ctx)

    async def on_list_tools(
        _ctx: ServerRequestContext, _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tools.list_tools())

    async def on_call_tool(
        _ctx: ServerRequestContext, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        return await asyncio.to_thread(tools.call, params.name, params.arguments)

    return Server(
        "market-research",
        version="0.1.0",
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def serve_mcp(ctx: ToolContext) -> None:
    server = build_server(ctx)

    async def main() -> None:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    asyncio.run(main())
