---
name: guarded-agent
description: Use when adding an AI assistant, chatbot or agent to an app that has its own API and users, when an agent must take actions for a signed-in user (create, change, approve, delete), or when asked how to make an agent's tool calls safe, permission-aware or human-approved.
---

# Guarded agent

An in-app assistant that acts as the signed-in user. Reads run at once. Every write waits for the user's click.
The agent can never do more than the person asking, because its tools are the app's own API, called with that
person's credential.

```
browser - POST /agent/chat ----> agent - MCP -> MCP server - HTTP + the user's token -> your API -> database
        <- reply, or pending ---   model -> act                      reads: run now
        - POST /agent/confirm -->  model -> confirm (pause) -> act   writes: wait for the click
```

Everything is in this skill's folder:

| File | Use it for |
|---|---|
| `rules.md` | The 25 rules, each with its reason and its check. The design is these rules. Read it first. |
| `template/` | A working Python reference (FastAPI, LangGraph, MCP) for a tiny Tasks app, with 26 tests. |

## Before you build

Read the host app and write down:

1. How a request proves who it is (Authorization header, cookie, session). The tools must send that same proof.
2. Which routes only read and which change something.
3. Where rights are checked. If a check lives only in the frontend, stop and move it into the API first: the
   agent calls the API directly and would skip it.
4. Whether the API says which actions are allowed on a record right now (rule 18). If it does not, add that
   field to the API, or drop the "next steps" line from the prompt.
5. The database, and how migrations run.

## Build order

Each step ends with a check. Start the next step only when the check passes.

1. **Tools.** One thin tool per API route the assistant needs, in an MCP server. Mark each one read or write.
   Start from `template/mcp_server.py`. Run it as its own process beside the app, on loopback or a private
   network; it needs no public address.
   Check: a test lists the tools, asserts the exact read set and write set, and asserts each write tool hits the
   right route with the user's credential.
2. **Agent.** The graph: model, confirm (pause), act, cancel. Start from `template/agent.py`; change only the
   lines marked `ADAPT`.
   Check: the graph tests in `template/test_agent.py` pass against your tool names, with a scripted fake model.
3. **Routes and tables.** Chat, confirm, feedback, memory, admin log. `template/routes.py`, `store.py`,
   `schema.sql`.
   Check: the route tests pass; a second user gets 404 on the first user's thread.
4. **Prompt.** Adapt `system_prompt` to the app's words and workflows. Keep rules 15 to 18.
5. **Confirm card.** The UI contract:
   ```
   POST /agent/chat     {message, thread_id?}             -> {thread_id, reply, tools_used, pending, turn_id}
   POST /agent/confirm  {thread_id, pending_id, approve}  -> same shape
   pending = null | {id, actions: [{id, tool, args, summary}]}
   ```
   Show one card that lists every `actions[].summary`, with one Confirm and one Cancel for the lot. Send
   `pending.id` back with `approve: true` or `false`. Show `summary` as given; never the model's reply in its
   place. Disable both buttons on the first click.
6. **Evals.** Write cases for the app in `cases.json` and fixtures in `run_evals.py`, then run them on the real
   model. Check: every case passes, or each failure is understood and written down.

## What a first draft gets wrong

A capable first design already forwards the user's token and gates writes. It usually still does these:

| A first draft | Do this instead | Rule |
|---|---|---|
| Queues the write, tells the model "awaiting confirmation", ends the turn | Pause the run and resume it on Confirm, so the model gets the real result | 5 |
| Runs the reads of a step at once and holds only its writes | Hold the whole step | 6 |
| Leaves a pending change valid after the chat moves on | A new message cancels it; a stale Confirm gets 409 | 8 |
| Says nothing to the model when the user cancels | Cancel is a tool result | 8 |
| Lets a double click on Confirm run the write twice | One click, one write: claim the pending id once | 8 |
| Keeps a hand-written `is_write` flag beside each tool | The tool's own read hint decides; no hint means write | 3 |
| Trusts the pause alone | The step that runs tools re-checks | 9 |
| Sends whole tool results and unbounded messages to the model | Cap all four sizes | 14 |
| Skips memory, or lets the model write it freely | Memory only through Confirm, in the user's words | 21 |
| Logs tool calls only | Log the turn, and let users rate it | 22 |
| Tests live against the real app | Fixture results; stop at Confirm | 25 |
| Gives the model its name and role only | Prompt rules 15 to 18 | 15-18 |

## Other stacks

- **Python with FastAPI:** copy `template/` into the app's layout and adapt it.
- **Another Python framework:** `agent.py` needs only an exception type with a status; swap `HTTPException`.
- **JavaScript or TypeScript:** LangGraph.js has the same `interrupt` and checkpointers, and MCP has a TypeScript
  SDK. Port file by file and port the tests with them.
- **No LangGraph:** the rules still hold. You must store the paused tool calls and resume the loop yourself.
  Rules 5 to 9 are the part that is easy to get wrong.

The template pins `mcp>=2.3,<3` and `langgraph>=1.2,<2`. On other versions, check the import names against the
installed package before you copy.

## Done when

- The template's tests, renamed to the app's tools, all pass.
- The evals have run on the real model.
- You have walked `rules.md` top to bottom and can point to the code for every **must** rule.
