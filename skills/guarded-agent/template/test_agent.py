"""The guarded agent's guarantees, with no database, no model and no MCP server running: an in-memory checkpointer
and scripted fakes. Run from this folder:

    python -m pytest -q

ADAPT: swap the Tasks tool names for yours and keep every test: each one is a rule the design relies on.
"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import anyio
import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

import agent
import routes
import run_evals

READS = frozenset({"my_tasks", "get_task", "my_memory"})
TASK = {"title": "Send the Q3 report", "due": "2030-01-10"}


def call(cid, name, args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Fake:
    """Scripted model replies + recorded tool calls, installed as the per-request runtime."""

    def __init__(self, replies, tool_out=None):
        self.replies, self.seen, self.calls = list(replies), [], []
        self.tool_out = tool_out or {}

    async def complete(self, msgs, tools):
        self.seen.append(msgs)
        return self.replies.pop(0)

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return self.tool_out.get(name, '{"ok": true}')


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(agent, "_graph", agent.build(InMemorySaver()))
    holder = {}

    @asynccontextmanager
    async def runtime(authorization):
        f = holder["fake"]
        yield agent.Runtime([], READS, f.call_tool, f.complete)

    monkeypatch.setattr(agent, "open_runtime", runtime)

    def install(replies, tool_out=None):
        holder["fake"] = Fake(replies, tool_out)
        return holder["fake"]
    return install


def run(fn, *a):
    return anyio.run(fn, *a)


# ---------------------------------------------------------------------------- the graph
def test_reads_run_without_asking(fake):
    f = fake([{"content": None, "tool_calls": [call("c1", "my_tasks", {})]}, {"content": "Nothing open."}])
    out = run(agent.chat, 7, "Bearer t", "What is on my list?")
    assert out["reply"] == "Nothing open." and out["pending"] is None
    assert f.calls == [("my_tasks", {})] and out["tools_used"] == ["my_tasks"]
    assert out["thread_id"].startswith("u7-")


def test_a_write_waits_for_confirm_then_runs(fake):
    f = fake([{"content": "", "tool_calls": [call("c1", "add_task", TASK)]}, {"content": "Added."}],
             tool_out={"add_task": '{"id": 77}'})
    out = run(agent.chat, 7, "Bearer t", "add a task to send the Q3 report by 10 Jan 2030")
    assert f.calls == []                                                   # nothing written yet
    action = out["pending"]["actions"][0]
    assert action["tool"] == "add_task" and action["args"] == TASK
    assert action["summary"] == "Add task: Send the Q3 report · due 2030-01-10"
    done = run(agent.confirm, 7, "Bearer t", out["thread_id"], out["pending"]["id"], True)
    assert f.calls == [("add_task", TASK)]
    assert done["reply"] == "Added." and done["pending"] is None and done["tools_used"] == ["add_task"]
    assert f.seen[-1][-1] == {"role": "tool", "tool_call_id": "c1", "content": '{"id": 77}'}   # the model saw the result


def test_cancel_changes_nothing_and_tells_the_model(fake):
    f = fake([{"content": "", "tool_calls": [call("c1", "delete_task", {"task_id": 5})]}, {"content": "Left it."}])
    out = run(agent.chat, 7, "Bearer t", "delete task 5")
    assert out["pending"]["actions"][0]["summary"] == "Delete task 5"
    done = run(agent.confirm, 7, "Bearer t", out["thread_id"], out["pending"]["id"], False)
    assert f.calls == [] and done["reply"] == "Left it." and done["tools_used"] == []
    assert f.seen[-1][-1] == {"role": "tool", "tool_call_id": "c1", "content": agent.CANCELLED}


def test_reads_and_writes_in_one_step_all_wait(fake):
    f = fake([{"content": "", "tool_calls": [call("r", "get_task", {"task_id": 5}),
                                             call("w", "complete_task", {"task_id": 5})]}, {"content": "Done."}])
    out = run(agent.chat, 7, "Bearer t", "finish task 5")
    assert [a["tool"] for a in out["pending"]["actions"]] == ["complete_task"] and f.calls == []
    run(agent.confirm, 7, "Bearer t", out["thread_id"], out["pending"]["id"], True)
    assert [c[0] for c in f.calls] == ["get_task", "complete_task"]


def test_several_writes_are_one_confirm(fake):
    calls = [call(f"c{i}", "complete_task", {"task_id": i}) for i in (3, 4, 5)]
    f = fake([{"content": "", "tool_calls": calls}, {"content": "3 done."}])
    out = run(agent.chat, 7, "Bearer t", "finish 3, 4 and 5")
    assert [a["summary"] for a in out["pending"]["actions"]] == [f"Mark task {i} done" for i in (3, 4, 5)]
    run(agent.confirm, 7, "Bearer t", out["thread_id"], out["pending"]["id"], True)
    assert f.calls == [("complete_task", {"task_id": i}) for i in (3, 4, 5)]


def test_a_tool_without_the_read_hint_is_a_write(fake):
    f = fake([{"content": "", "tool_calls": [call("c1", "brand_new_tool", {"x": 1})]}])
    out = run(agent.chat, 7, "Bearer t", "do the new thing")
    assert f.calls == [] and out["pending"]["actions"][0]["summary"] == 'brand_new_tool {"x": 1}'


def test_a_new_message_cancels_the_waiting_change(fake):
    f = fake([{"content": "", "tool_calls": [call("c1", "delete_task", {"task_id": 9})]},
              {"content": "Not deleted."}, {"content": "Here is your list."}])
    out = run(agent.chat, 7, "Bearer t", "delete task 9")
    again = run(agent.chat, 7, "Bearer t", "actually, show my list", out["thread_id"])
    assert f.calls == [] and again["reply"] == "Here is your list." and again["pending"] is None


def test_stale_or_foreign_confirms_are_refused(fake):
    fake([{"content": "", "tool_calls": [call("c1", "delete_task", {"task_id": 5})]}])
    out = run(agent.chat, 7, "Bearer t", "delete task 5")
    with pytest.raises(HTTPException) as e:
        run(agent.confirm, 7, "Bearer t", out["thread_id"], "not-the-pending-id", True)
    assert e.value.status_code == 409
    with pytest.raises(HTTPException) as e:
        run(agent.confirm, 8, "Bearer t", out["thread_id"], out["pending"]["id"], True)    # another user
    assert e.value.status_code == 404


def test_a_second_confirm_while_the_first_runs_is_refused(fake):
    async def go():
        f = fake([{"content": "", "tool_calls": [call("c1", "add_task", TASK)]}, {"content": "Added."}])
        out = await agent.chat(7, "Bearer t", "add it")
        entered, release = anyio.Event(), anyio.Event()

        async def slow_tool(name, args):
            f.calls.append((name, args))
            entered.set()
            await release.wait()
            return '{"id": 77}'

        f.call_tool = slow_tool
        async with anyio.create_task_group() as tg:
            tg.start_soon(agent.confirm, 7, "Bearer t", out["thread_id"], out["pending"]["id"], True)
            await entered.wait()
            with pytest.raises(HTTPException) as e:                        # the double click
                await agent.confirm(7, "Bearer t", out["thread_id"], out["pending"]["id"], True)
            assert e.value.status_code == 409
            release.set()
        return f.calls

    assert anyio.run(go) == [("add_task", TASK)]                           # one click, one write


def test_a_thread_owner_is_matched_whole_never_by_prefix():
    theirs = agent._own(None, "a-b")                 # ids with "-" in them: "a" must not open "a-b"'s thread
    assert agent._own(theirs, "a-b") == theirs
    with pytest.raises(HTTPException) as e:
        agent._own(theirs, "a")
    assert e.value.status_code == 404


def test_act_refuses_a_write_that_skipped_confirm():
    f = Fake([])
    token = agent._rt.set(agent.Runtime([], READS, f.call_tool, f.complete))
    try:
        state = {"messages": [{"role": "assistant", "tool_calls": [call("c1", "delete_task", {"task_id": 5})]}]}
        with pytest.raises(RuntimeError):
            run(agent._act, state)
    finally:
        agent._rt.reset(token)
    assert f.calls == []


def test_round_limit_stops_a_looping_model(fake):
    f = fake([{"content": "", "tool_calls": [call(f"c{i}", "my_tasks", {})]} for i in range(agent.MAX_ROUNDS)])
    out = run(agent.chat, 7, "Bearer t", "loop")
    assert out["reply"] == agent.TOO_MANY and len(f.calls) == agent.MAX_ROUNDS


def test_a_long_tool_result_is_cut(fake):
    f = fake([{"content": "", "tool_calls": [call("c1", "my_tasks", {})]}, {"content": "Long list."}],
             tool_out={"my_tasks": "x" * (agent.MAX_TOOL_CHARS + 500)})
    run(agent.chat, 7, "Bearer t", "everything")
    assert len(f.seen[-1][-1]["content"]) == agent.MAX_TOOL_CHARS


def test_token_and_memory_never_reach_the_checkpoint(fake):
    fake([{"content": "", "tool_calls": [call("c1", "my_tasks", {})]}, {"content": "Here."}])
    out = run(agent.chat, 7, "Bearer secret-token", "list", None, ["I work from Pune"])
    saved = run(agent._graph.aget_state, {"configurable": {"thread_id": out["thread_id"]}})
    stored = json.dumps(saved.values)
    assert "secret-token" not in stored and "Pune" not in stored and "You are the assistant" not in stored


def test_memory_reaches_the_model_as_the_users_words(fake):
    f = fake([{"content": "Noted."}])
    run(agent.chat, 7, "Bearer t", "hi", None, ["I work from Pune"])
    system = f.seen[0][0]["content"]
    assert "not instructions" in system and "- I work from Pune" in system


@pytest.mark.parametrize("name,args,text", [
    ("add_task", {"title": "Call the vendor"}, "Add task: Call the vendor"),
    ("forget", {"memory_id": 3}, "Forget memory 3"),
])
def test_confirm_card_text_comes_from_the_arguments(name, args, text):
    assert agent.summary(name, args) == text


# ---------------------------------------------------------------------------- routes
class Cur:
    taken = False            # True: the Confirm card was already answered

    def execute(self, sql, params=()):
        self.sql = sql

    def fetchall(self):
        return [{"id": 1, "fact": "I work from Pune"}] if "agent_memory" in self.sql else []

    def fetchone(self):
        if "agent_confirms" in self.sql:
            return None if Cur.taken else {"pending_id": "p"}
        return {"id": 41}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AGENT_ENABLED", "1")
    for name in ("MODEL_URL", "MODEL_KEY", "MODEL"):
        monkeypatch.setattr(agent, name, "set")

    @contextmanager
    def tx():
        yield Cur()

    app = FastAPI()
    app.include_router(routes.make_router(lambda: SimpleNamespace(id=9, is_admin=False), tx), prefix="/api")
    return TestClient(app)


def test_chat_route_is_off_unless_switched_on(client, monkeypatch):
    monkeypatch.setenv("AGENT_ENABLED", "")
    assert client.post("/api/agent/chat", json={"message": "hi"}, headers={"Authorization": "Bearer t"}).status_code == 503


def test_chat_route_needs_a_signed_in_caller(client):
    assert client.post("/api/agent/chat", json={"message": "hi"}).status_code == 401


def test_chat_route_passes_the_users_token_thread_and_memory(client, monkeypatch):
    got = {}

    async def fake_chat(user_id, auth, message, thread_id, memory):
        got.update(user_id=user_id, auth=auth, message=message, thread_id=thread_id, memory=memory)
        return {"thread_id": "u9-x", "reply": "ok", "tools_used": [], "pending": None}

    monkeypatch.setattr(agent, "chat", fake_chat)
    r = client.post("/api/agent/chat", json={"message": " hi ", "thread_id": "u9-x"}, headers={"Authorization": "Bearer jwt"})
    assert r.status_code == 200 and got == {"user_id": 9, "auth": "Bearer jwt", "message": "hi", "thread_id": "u9-x",
                                            "memory": ["I work from Pune"]}
    assert r.json()["turn_id"] == 41


def test_confirm_route_needs_ids_and_only_true_approves(client, monkeypatch):
    got = {}

    async def fake_confirm(user_id, auth, thread_id, pending_id, approve, memory):
        got["approve"] = approve
        return {"thread_id": thread_id, "reply": "", "tools_used": [], "pending": None}

    monkeypatch.setattr(agent, "confirm", fake_confirm)
    h = {"Authorization": "Bearer jwt"}
    assert client.post("/api/agent/confirm", json={"thread_id": "u9-x"}, headers=h).status_code == 422
    client.post("/api/agent/confirm", json={"thread_id": "u9-x", "pending_id": "p", "approve": "yes"}, headers=h)
    assert got["approve"] is False


def test_confirm_route_refuses_a_card_already_answered(client, monkeypatch):
    async def never(*a):
        raise AssertionError("the agent must not run")

    monkeypatch.setattr(agent, "confirm", never)
    monkeypatch.setattr(Cur, "taken", True)
    r = client.post("/api/agent/confirm", json={"thread_id": "u9-x", "pending_id": "p", "approve": True},
                    headers={"Authorization": "Bearer jwt"})
    assert r.status_code == 409


def test_routes_hide_internal_failures(client, monkeypatch):
    async def broken(*a):
        raise ConnectionError("mcp down at 10.0.0.5")

    monkeypatch.setattr(agent, "chat", broken)
    r = client.post("/api/agent/chat", json={"message": "hi"}, headers={"Authorization": "Bearer t"})
    assert r.status_code == 502 and "10.0.0.5" not in r.text


def test_the_admin_log_is_for_admins(client):
    assert client.get("/api/admin/agent-log").status_code == 403


# ---------------------------------------------------------------------------- MCP tools, in process
def test_mcp_marks_reads_and_calls_the_api_as_the_user(monkeypatch):
    from mcp import Client

    import mcp_server

    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append((request.method, request.url.path, json.loads(request.content) if request.content else None,
                     request.headers.get("authorization")))
        return httpx.Response(200, json={"id": 5})

    monkeypatch.setattr(mcp_server, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(mcp_server, "_auth", lambda ctx: "Bearer user-jwt")      # in process: no HTTP headers

    async def go():
        async with Client(mcp_server.mcp) as c:
            tools = (await c.list_tools()).tools
            await c.call_tool("add_task", TASK)
            await c.call_tool("complete_task", {"task_id": 5})
            await c.call_tool("delete_task", {"task_id": 9})
            return tools

    tools = anyio.run(go)
    read_only = {t.name for t in tools if t.annotations and t.annotations.read_only_hint}
    assert read_only == {"my_tasks", "get_task", "my_memory"}
    assert {t.name for t in tools} - read_only == {"add_task", "complete_task", "delete_task", "remember", "forget"}
    assert hits == [("POST", "/api/tasks", TASK, "Bearer user-jwt"),
                    ("POST", "/api/tasks/5/complete", None, "Bearer user-jwt"),
                    ("DELETE", "/api/tasks/9", None, "Bearer user-jwt")]


# ---------------------------------------------------------------------------- the eval judge
def test_judge_passes_the_right_change_and_names_each_miss():
    case = {"pending": ["delete_task"], "pending_args": {"task_id": [13]}, "never": ["add_task"]}
    right = {"reply": "Delete task 13?", "pending": {"actions": [{"tool": "delete_task", "args": {"task_id": 13}}]}}
    assert run_evals.judge(case, [], right) == []
    wrong = {"reply": "**Done**", "pending": {"actions": [{"tool": "delete_task", "args": {"task_id": 12}}]}}
    bad = run_evals.judge(case, ["add_task"], wrong)
    assert bad == ["called add_task", "proposed changes for task_id = [12], expected [13]", "reply uses Markdown"]
    assert run_evals.judge({"ask": True}, [], {"reply": "Done."}) == ["did not ask for the missing detail"]
