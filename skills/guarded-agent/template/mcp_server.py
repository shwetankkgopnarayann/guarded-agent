"""MCP server: your app's REST API as tools an agent can call.

A thin layer over the REST API, never over the database: every tool calls the API with the caller's own
`Authorization` header, so the API's rights checks apply unchanged and the agent can never do more than the person
asking.

Read tools carry `readOnlyHint`. Every other tool changes data, and the agent (agent.py) pauses for the user's Confirm
before running it: a tool without the hint is treated as a write (default deny).

    python mcp_server.py            # streamable HTTP on MCP_HOST:MCP_PORT (default 127.0.0.1:8125), path /mcp

APP_API_URL: where your API runs (default http://127.0.0.1:8000).

ADAPT: the tools below are a tiny Tasks example; replace them with your API's routes. Keep `_auth`, `_call` and the
three annotations. A docstring is what the model reads: say what the tool returns, which ids it needs and where they
come from, and what the model must never invent.
"""
from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

API_URL = os.environ.get("APP_API_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = 60.0
transport: httpx.AsyncBaseTransport | None = None     # tests install an httpx.MockTransport here
READ = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)
DELETE = ToolAnnotations(read_only_hint=False, destructive_hint=True)

mcp = MCPServer("tasks", instructions="Tools over the Tasks API, acting as the signed-in user.")     # ADAPT


def _auth(ctx: Context) -> str:
    auth = (ctx.headers or {}).get("authorization")
    if not auth:
        raise ToolError("Not signed in: the request carried no Authorization header")
    return auth


async def _call(ctx: Context, method: str, path: str, *, params: dict | None = None, body: Any = None) -> Any:
    # trust_env=False: the API is on loopback, so a proxy set in the environment must never carry this call
    async with httpx.AsyncClient(base_url=API_URL, headers={"Authorization": _auth(ctx)}, timeout=TIMEOUT,
                                 transport=transport, trust_env=False) as client:
        r = await client.request(method, path, params={k: v for k, v in (params or {}).items() if v is not None},
                                 json=body)
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.text[:300]
        raise ToolError(f"{r.status_code}: {detail}")
    return r.json() if r.content else {"ok": True}


# ---------------------------------------------------------------------------- read
@mcp.tool(annotations=READ)
async def my_tasks(ctx: Context, page: int = 1, done: bool | None = None) -> dict:
    """My tasks, 25 a page, newest first. done=true / false filters. Each has an id (use it with get_task),
    title, due date, done, and allowed_actions."""
    return await _call(ctx, "GET", "/api/tasks", params={"page": page, "done": done})


@mcp.tool(annotations=READ)
async def get_task(ctx: Context, task_id: int) -> dict:
    """One task by its id (from my_tasks; never guess it), with its notes and the actions I may take on it now."""
    return await _call(ctx, "GET", f"/api/tasks/{task_id}")


# ---------------------------------------------------------------------------- write (the user confirms each one)
@mcp.tool(annotations=WRITE)
async def add_task(ctx: Context, title: str, due: str | None = None) -> dict:
    """Add one task to my list. due is YYYY-MM-DD, or empty for no date. Returns the new task with its id."""
    return await _call(ctx, "POST", "/api/tasks", body={"title": title, "due": due})


@mcp.tool(annotations=WRITE)
async def complete_task(ctx: Context, task_id: int) -> dict:
    """Mark one of my tasks done."""
    return await _call(ctx, "POST", f"/api/tasks/{task_id}/complete")


@mcp.tool(annotations=DELETE)
async def delete_task(ctx: Context, task_id: int) -> dict:
    """Delete one of my tasks for good."""
    return await _call(ctx, "DELETE", f"/api/tasks/{task_id}")


# ---------------------------------------------------------------------------- memory (routes.py serves these)
@mcp.tool(annotations=READ)
async def my_memory(ctx: Context) -> dict:
    """Facts I asked the assistant to remember, each with an id (use it with forget)."""
    return await _call(ctx, "GET", "/api/agent/memory")


@mcp.tool(annotations=WRITE)
async def remember(ctx: Context, fact: str) -> dict:
    """Remember one short fact about me for later chats, in my words, e.g. "I work from Pune".
    3-200 characters; at most 20 facts."""
    return await _call(ctx, "POST", "/api/agent/memory", body={"fact": fact})


@mcp.tool(annotations=DELETE)
async def forget(ctx: Context, memory_id: int) -> dict:
    """Forget one remembered fact by its id from my_memory."""
    return await _call(ctx, "DELETE", f"/api/agent/memory/{memory_id}")


def main() -> None:
    mcp.run("streamable-http", host=os.environ.get("MCP_HOST", "127.0.0.1"), port=int(os.environ.get("MCP_PORT", "8125")))


if __name__ == "__main__":
    main()
