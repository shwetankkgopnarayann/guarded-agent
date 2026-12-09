# guarded-agent

A Claude Code plugin for building an AI assistant into your own app, one that acts as the signed-in user and
cannot do more than that user can.

- **Tools are your API.** Each tool is a thin call to your REST API with the caller's own token. Your existing
  rights checks apply unchanged.
- **Reads run at once. Every write waits for a click.** The agent pauses, your UI shows a Confirm card built from
  the tool's arguments, and nothing is written until the user confirms.
- **Default deny.** A tool that is not marked read-only is treated as a write.
- **Memory, log and evals included.** Per-user memory that changes only through Confirm, a turn log users can
  rate, and an eval set that runs the real model against fixture data.

```
browser - POST /agent/chat ----> agent - MCP -> MCP server - HTTP + the user's token -> your API -> database
        <- reply, or pending ---   model -> act                      reads: run now
        - POST /agent/confirm -->  model -> confirm (pause) -> act   writes: wait for the click
```

## Install

In Claude Code:

```
/plugin marketplace add shwetankkgopnarayann/guarded-agent
/plugin install guarded-agent@guarded-agent
```

## Use

| Command | What it does |
|---|---|
| `/guarded-agent:guarded-agent` | Builds the assistant into the app you have open, step by step, with a check after each step. |
| `/guarded-agent:add-tool` | Adds one new ability to an existing guarded agent the safe way. |
| `/guarded-agent:audit` | Reviews an existing agent against the 25 rules and reports each failure with file and line. |

The skills also load on their own when you ask Claude for this kind of work, for example "add an AI assistant to
this app that can approve requests".

## What is inside

```
skills/guarded-agent/SKILL.md     the build order, and what first drafts get wrong
skills/guarded-agent/rules.md     the 25 rules, each with its reason and its check
skills/guarded-agent/template/    a working Python reference for a tiny Tasks app
skills/add-tool/SKILL.md
skills/audit/SKILL.md
```

The template:

| File | What it is |
|---|---|
| `agent.py` | The LangGraph agent: model, confirm (pause), act, cancel. |
| `mcp_server.py` | Your API as MCP tools, each marked read or write. |
| `routes.py` | FastAPI routes: chat, confirm, feedback, memory, admin log. |
| `store.py`, `schema.sql` | The turn log, ratings and per-user memory (Postgres). |
| `run_evals.py`, `cases.json` | The eval runner and its cases. |
| `test_agent.py` | 26 tests that need no model, no database and no running server. |

## Run the template's tests

```
cd skills/guarded-agent/template
pip install -r requirements.txt
python -m pytest -q
```

To run it for real, set `AGENT_ENABLED=1`, `AGENT_MODEL_URL`, `AGENT_MODEL_KEY` and `AGENT_MODEL` (any
OpenAI-compatible chat-completions endpoint), `APP_API_URL`, and `AGENT_DATABASE_URL` (Postgres, for
conversation state). Without `AGENT_DATABASE_URL` it keeps conversations in memory: fine on one process for a
trial, not for a deploy.

## What is and is not tested

The 26 tests pass on Python 3.12 with `mcp` 2.3, `langgraph` 1.2 and `fastapi` 0.143. They cover the graph, the
routes and the MCP tool list with a scripted fake model. The real transport path (agent to MCP server to API,
with the user's token forwarded and a 403 passed back) was checked by hand against a local fake API.

Not covered by those tests: the Postgres checkpointer path, the SQL in `store.py` against a real database, and
`run_evals.py` against a live model. The Tasks API the example tools call is not included; the tools are there to
be replaced with yours.

The design was extracted from an assistant running in production and rewritten around a neutral example.

## License

MIT
