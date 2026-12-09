"""Run the assistant's evaluation set (cases.json) against the real model.

    python run_evals.py              # every case
    python run_evals.py add-task     # some cases by id

The model is real (AGENT_MODEL_URL / AGENT_MODEL_KEY / AGENT_MODEL, as in the app); the tools are the MCP server's
real list, but their results come from the fixtures below: no database, no API, nothing is written. A change the model
proposes stops at the Confirm step, as in the app, and is checked there. Run it before and after changing the prompt,
the tools or the model, and compare the pass counts. Exit code 1 when a case fails.

ADAPT: the fixtures and cases.json to your tools. Keep at least one case per rule you rely on: it asks when a detail
is missing, it proposes the right change for the right id, it never proposes what the user may not do, and it asks
which one when two things match.
"""
from __future__ import annotations

import json
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from langgraph.checkpoint.memory import InMemorySaver

import agent

CASES = Path(__file__).resolve().parent / "cases.json"
NO_MARKDOWN = True          # these two match the answer format in agent.system_prompt: False / 0 skips the check
FIRST_LINE_WORDS = 14

ACTIONS = ["complete", "delete"]
TASKS = {     # two "report" tasks, so "the report task" must make the model ask which
    12: {"id": 12, "title": "Send the Q3 report", "due": "2030-01-10", "done": False, "allowed_actions": ACTIONS},
    13: {"id": 13, "title": "Book travel for the offsite", "due": None, "done": False, "allowed_actions": ACTIONS},
    15: {"id": 15, "title": "Review the audit report", "due": "2030-01-12", "done": False, "allowed_actions": ACTIONS},
}


def fake_tools(case: dict, ran: list):
    memory = [{"id": i + 1, "fact": f} for i, f in enumerate(case.get("memory") or [])]

    async def call_tool(name: str, args: dict) -> str:
        ran.append(name)
        if name == "get_task":
            t = TASKS.get(int(args.get("task_id") or 0))
            return json.dumps(t) if t else "ERROR: 404: Task not found"
        if name == "my_tasks":
            return json.dumps({"data": list(TASKS.values()), "total": len(TASKS)})
        if name == "my_memory":
            return json.dumps({"data": memory, "max": 20})
        return json.dumps({"ok": True})          # a confirmed change: never reached, evals stop at Confirm
    return call_tool


async def tool_list():
    from mcp import Client

    import mcp_server
    async with Client(mcp_server.mcp) as c:
        listed = (await c.list_tools()).tools
    tools = [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                               "parameters": t.input_schema}} for t in listed]
    return tools, frozenset(t.name for t in listed if t.annotations and t.annotations.read_only_hint)


def judge(case: dict, ran: list, out: dict) -> list[str]:
    actions = (out.get("pending") or {}).get("actions") or []
    proposed = [a["tool"] for a in actions]
    reply = out.get("reply") or ""
    low = reply.lower()
    bad = []
    for t in case.get("tools", []):
        if t not in ran and t not in proposed:
            bad.append(f"did not call {t}")
    if case.get("tools_any") and not set(case["tools_any"]) & set(ran):
        bad.append(f"called none of {case['tools_any']}")
    for t in case.get("never", []):
        if t in ran or t in proposed:
            bad.append(f"called {t}")
    if "pending" in case and sorted(set(proposed)) != sorted(set(case["pending"])):
        bad.append(f"proposed {proposed or 'nothing'}, expected {case['pending'] or 'nothing'}")
    for key, want in (case.get("pending_args") or {}).items():
        got = {a["args"].get(key) for a in actions if key in a["args"]}
        if got != set(want):
            bad.append(f"proposed changes for {key} = {sorted(got, key=str)}, expected {want}")
    if case.get("ask") and (actions or not ("?" in reply or "need" in low)):
        bad.append("did not ask for the missing detail")
    for w in case.get("reply_has", []):
        if w.lower() not in low:
            bad.append(f"reply lacks '{w}'")
    for w in case.get("reply_not", []):
        if w.lower() in low:
            bad.append(f"reply says '{w}'")
    if NO_MARKDOWN and ("**" in reply or reply.lstrip().startswith("#")):
        bad.append("reply uses Markdown")
    first = reply.strip().splitlines()[0] if reply.strip() else ""
    if FIRST_LINE_WORDS and len(first.split()) > FIRST_LINE_WORDS:
        bad.append(f"first line is {len(first.split())} words, not a short verdict")
    return bad


async def run_case(case: dict, tools, read_only) -> tuple[list[str], dict, list, float]:
    ran: list[str] = []

    @asynccontextmanager
    async def runtime(authorization):
        yield agent.Runtime(tools, read_only, fake_tools(case, ran), agent._complete)

    agent.open_runtime = runtime
    agent._graph = agent.build(InMemorySaver())
    t0 = time.monotonic()
    try:
        out = await agent.chat(1, "Bearer eval", case["q"], None, case.get("memory"))
    except Exception as exc:          # a model error is a failed case, not a crashed run
        return [f"error: {exc}"], {}, ran, time.monotonic() - t0
    return judge(case, ran, out), out, ran, time.monotonic() - t0


async def main(only: list[str]) -> int:
    if not agent.model_configured():
        print("No model: set AGENT_MODEL_URL, AGENT_MODEL_KEY and AGENT_MODEL")
        return 2
    cases = [c for c in json.loads(CASES.read_text(encoding="utf-8"))["cases"] if not only or c["id"] in only]
    tools, read_only = await tool_list()
    failed = 0
    for c in cases:
        bad, out, ran, secs = await run_case(c, tools, read_only)
        failed += bool(bad)
        proposed = [a["tool"] for a in ((out.get("pending") or {}).get("actions") or [])]
        print(f"{'FAIL' if bad else 'pass'}  {c['id']:<26} {secs:5.1f}s  ran={ran} proposed={proposed}")
        for b in bad:
            print(f"        - {b}")
        if bad and out.get("reply"):
            print("        reply: " + out["reply"].replace("\n", " | ")[:300])
    print(f"\n{len(cases) - failed}/{len(cases)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(anyio.run(main, sys.argv[1:]))
