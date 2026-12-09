"""HTTP routes for the assistant (FastAPI). See agent.py.

    app.include_router(make_router(current_user, tx), prefix="/api")

ADAPT: `current_user` is your auth dependency (its result needs `.id` and `.is_admin`); `tx` is your context manager
that yields a cursor returning dict rows inside a transaction.

Every answer is logged (agent_turns) with a `turn_id` the person can rate; admins read the log. Each person has a
short memory the model sees on their turns; the assistant adds or removes facts only through a Confirm card (the MCP
tools remember / forget call the memory routes below).
"""
from __future__ import annotations

import logging
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

import agent
import store

log = logging.getLogger("agent")


def make_router(current_user, tx) -> APIRouter:
    router = APIRouter(tags=["agent"])

    def ready(request: Request) -> str:
        if os.environ.get("AGENT_ENABLED", "").lower() not in ("1", "true", "yes"):
            raise HTTPException(503, "The assistant is switched off")
        if not agent.model_configured():
            raise HTTPException(503, "The assistant has no model: set AGENT_MODEL_URL, AGENT_MODEL_KEY and AGENT_MODEL")
        auth = request.headers.get("authorization")
        if not auth:
            raise HTTPException(401, "Sign in to use the assistant")
        # ADAPT: if your API also accepts machine credentials (API keys), refuse them here: the assistant is for people
        return auth

    def facts_of(user_id) -> list[str]:
        try:
            with tx() as cur:
                return [m["fact"] for m in store.memory(cur, user_id)]
        except Exception as exc:          # memory is a help, never a reason to fail the turn
            log.warning("agent memory for user %s not loaded: %s", user_id, exc)
            return []

    def log_turn(user_id, kind, thread_id, message, out, ms, error=None) -> int | None:
        try:
            with tx() as cur:
                return store.log_turn(cur, thread_id=(out or {}).get("thread_id") or thread_id or "", user_id=user_id,
                                      kind=kind, message=message, out=out, ms=ms, error=error)
        except Exception as exc:          # the log never breaks the answer
            log.warning("agent turn for user %s not logged: %s", user_id, exc)
            return None

    def claim(user_id, pending_id: str) -> bool:      # unlike memory and the log, this one fails closed
        with tx() as cur:
            return store.claim(cur, user_id, pending_id)

    async def run(user, kind: str, thread_id: str | None, message: str | None, make) -> dict:
        facts = await run_in_threadpool(facts_of, user.id)
        t0 = time.monotonic()
        ms = lambda: int((time.monotonic() - t0) * 1000)      # noqa: E731
        try:
            out = await make(facts)
        except HTTPException as exc:
            await run_in_threadpool(log_turn, user.id, kind, thread_id, message, None, ms(), str(exc.detail))
            raise
        except Exception as exc:      # MCP server down, model unreachable: say so, never a bare 500 with internals
            log.exception("agent turn for user %s failed: %s", user.id, exc)
            await run_in_threadpool(log_turn, user.id, kind, thread_id, message, None, ms(), type(exc).__name__)
            raise HTTPException(502, "The assistant is unavailable right now") from exc
        out["turn_id"] = await run_in_threadpool(log_turn, user.id, kind, thread_id, message, out, ms())
        return out

    @router.post("/agent/chat")
    async def chat(payload: dict, request: Request, user=Depends(current_user)) -> dict:
        """Ask the assistant: {"message": "...", "thread_id": "<from the last answer, or omit for a new chat>"}.
        Answers {thread_id, reply, tools_used, pending, turn_id}. A change it wants to make comes back as `pending`
        and happens only after POST /agent/confirm."""
        auth = ready(request)
        message = agent.clean_message(payload.get("message"))
        tid = payload.get("thread_id")
        return await run(user, "chat", tid, message, lambda facts: agent.chat(user.id, auth, message, tid, facts))

    @router.post("/agent/confirm")
    async def confirm(payload: dict, request: Request, user=Depends(current_user)) -> dict:
        """Confirm or cancel the change the assistant is waiting on: {"thread_id", "pending_id", "approve": true|false}."""
        auth = ready(request)
        if not isinstance(payload.get("thread_id"), str) or not isinstance(payload.get("pending_id"), str):
            raise HTTPException(422, "thread_id and pending_id are required")
        approve = payload.get("approve") is True        # only a real `true` approves
        if not await run_in_threadpool(claim, user.id, payload["pending_id"]):
            raise HTTPException(409, "That change was already answered.")      # one click, one write
        return await run(user, "confirm", payload["thread_id"], "Confirm" if approve else "Cancel",
                         lambda facts: agent.confirm(user.id, auth, payload["thread_id"], payload["pending_id"],
                                                     approve, facts))

    @router.post("/agent/feedback")
    def feedback(payload: dict, user=Depends(current_user)) -> dict:
        """Rate one of my answers: {"turn_id", "rating": 1 | -1, "comment": optional}."""
        if not isinstance(payload.get("turn_id"), int) or not isinstance(payload.get("rating"), int):
            raise HTTPException(422, "turn_id and rating are required")
        with tx() as cur:
            return store.rate(cur, user.id, payload["turn_id"], payload["rating"], payload.get("comment"))

    # ------------------------------------------------------------------------ memory
    @router.get("/agent/memory")
    def memory(user=Depends(current_user)) -> dict:
        """What the assistant remembers about me: [{id, fact}]."""
        with tx() as cur:
            return {"data": store.memory(cur, user.id), "max": store.MAX_FACTS}

    @router.post("/agent/memory")
    def remember(payload: dict, user=Depends(current_user)) -> dict:
        """Add one fact: {"fact": "I work from Pune"} (3-200 characters, 20 at most)."""
        with tx() as cur:
            return store.remember(cur, user.id, payload.get("fact"))

    @router.delete("/agent/memory/{memory_id}")
    def forget(memory_id: int, user=Depends(current_user)) -> dict:
        """Remove one of my facts."""
        with tx() as cur:
            return store.forget(cur, user.id, memory_id)

    # ------------------------------------------------------------------------ admin log
    @router.get("/admin/agent-log")
    def agent_log(page: int = 1, rated: str | None = None, user=Depends(current_user)) -> dict:
        """Admins: what people asked, the tools that ran, what was proposed, and the ratings. rated = up | down | any."""
        if not user.is_admin:
            raise HTTPException(403, "Admins only")
        with tx() as cur:
            return store.turns(cur, page, rated)

    return router
