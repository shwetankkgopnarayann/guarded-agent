"""The assistant's turn log, feedback and per-user memory (tables in schema.sql).

Every function takes a DB-API cursor that returns rows as dicts (psycopg `dict_row`), inside the caller's transaction.

    log_turn(cur, ...) -> turn id                    one row per chat / confirm answer (never the login token)
    rate(cur, user_id, turn_id, rating, comment)     a person rates their own turn only
    turns(cur, page, rated)                          admins: newest first, rated = up | down | any
    claim(cur, user_id, pending_id) -> bool          a Confirm card is answered once
    memory(cur, user_id) -> [{id, fact}]             what the assistant may know about this user
    remember(cur, user_id, fact) / forget(cur, user_id, memory_id)
"""
from __future__ import annotations

import json

from fastapi import HTTPException

MAX_FACTS = 20
MAX_FACT_CHARS = 200
PAGE = 50


def log_turn(cur, *, thread_id: str, user_id, kind: str, message: str | None, out: dict | None, ms: int,
             error: str | None = None) -> int:
    out = out or {}
    cur.execute("insert into agent_turns(thread_id, user_id, kind, message, reply, tools_used, pending, ms, error)"
                " values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                (thread_id, user_id, kind, message, out.get("reply"), json.dumps(out.get("tools_used") or []),
                 json.dumps(out["pending"]) if out.get("pending") else None, ms, error))
    return cur.fetchone()["id"]


def rate(cur, user_id, turn_id: int, rating: int, comment: str | None) -> dict:
    if rating not in (-1, 1):
        raise HTTPException(422, "Rating is 1 (helpful) or -1 (not helpful)")
    cur.execute("update agent_turns set rating = %s, comment = %s, rated_at = now()"
                " where id = %s and user_id = %s returning id, rating",
                (rating, (comment or "").strip()[:500] or None, turn_id, user_id))
    row = cur.fetchone()
    if not row:
        raise HTTPException(404, "No such answer")
    return dict(row)


def turns(cur, page: int = 1, rated: str | None = None) -> dict:
    where = {"down": "rating = -1", "up": "rating = 1", "any": "rating is not null"}.get(rated or "", "true")
    cur.execute(f"select * from agent_turns where {where} order by id desc limit %s offset %s",
                (PAGE, (max(page, 1) - 1) * PAGE))
    data = [dict(r) for r in cur.fetchall()]
    cur.execute("select count(*) n, count(*) filter (where rating = 1) up, count(*) filter (where rating = -1) down"
                " from agent_turns")
    return {"data": data, "counts": dict(cur.fetchone() or {})}


def claim(cur, user_id, pending_id: str) -> bool:
    """True the first time a Confirm card is answered; False for a second click, on this worker or another."""
    cur.execute("insert into agent_confirms(pending_id, user_id) values (%s, %s) on conflict do nothing"
                " returning pending_id", (pending_id, user_id))
    return cur.fetchone() is not None


def memory(cur, user_id) -> list[dict]:
    cur.execute("select id, fact from agent_memory where user_id = %s order by id", (user_id,))
    return [dict(r) for r in cur.fetchall()]


def remember(cur, user_id, fact: str) -> dict:
    fact = " ".join(str(fact or "").split())
    if not 3 <= len(fact) <= MAX_FACT_CHARS:
        raise HTTPException(422, f"A memory is 3 to {MAX_FACT_CHARS} characters")
    cur.execute("select count(*) n from agent_memory where user_id = %s", (user_id,))
    if cur.fetchone()["n"] >= MAX_FACTS:
        raise HTTPException(409, f"The assistant keeps at most {MAX_FACTS} memories; forget one first")
    cur.execute("insert into agent_memory(user_id, fact) values (%s, %s) returning id, fact", (user_id, fact))
    return dict(cur.fetchone())


def forget(cur, user_id, memory_id: int) -> dict:
    cur.execute("delete from agent_memory where id = %s and user_id = %s returning id", (memory_id, user_id))
    if not cur.fetchone():
        raise HTTPException(404, "No such memory")
    return {"ok": True, "id": memory_id}
