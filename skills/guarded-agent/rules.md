# The guarded-agent rules

The design is these rules. Each has a reason and a way to check it. Names in `[brackets]` point into `template/`.
Rules marked **must** protect data or rights: an agent that breaks one is not safe to ship.

## Tools

1. **must** Tools call the app's API. Never the database, an ORM or an internal service.
   Why: rights checks live in the API. A second path around it will drift and leak.
   Check: no database import in the tool code. `[mcp_server._call]`
2. **must** Every tool call carries the caller's own credential. No service account, no admin token, and no tool
   argument that says who the user is or what role they have.
   Why: the agent can then never do more than the person asking.
   Check: a user without the right gets the API's 403 back through the tool. `[mcp_server._auth]`
3. **must** Each tool declares itself read or write. A tool that does not declare read is a write.
   The agent takes this from the tool list itself, not from a second hand-kept table.
   Why: a forgotten flag must fail safe.
   Check: `test_a_tool_without_the_read_hint_is_a_write`. `[READ / WRITE / DELETE, agent.open_runtime]`
4. Tool descriptions are written for the model: what comes back, which ids are needed and which tool gives them,
   what must never be invented.

## Writes

5. **must** Every write waits for the user's click. The run pauses and resumes on Confirm, so the model receives
   the real tool result and can continue. Queuing the write and telling the model "pending" is not this.
   Check: `test_a_write_waits_for_confirm_then_runs`. `[agent._confirm, interrupt()]`
6. **must** When one model step holds reads and writes, the whole step waits.
   Why: a read that ran early can be stale by the time the write is confirmed.
   Check: `test_reads_and_writes_in_one_step_all_wait`.
7. **must** The Confirm card text is built by code from the tool arguments. Never from the model's prose.
   A write tool with no summary line yet shows its raw arguments. When the arguments hold only an id, have code
   fetch the record's name for the card; never take it from the model.
   Why: the user must approve what will run, not what the model says will run. `[agent.SUMMARIES]`
8. **must** Cancel is a tool result ("CANCELLED: ... nothing was changed"), so the model knows.
   A new message while a change waits cancels it. A Confirm that does not name the current pending id gets 409.
   Only a literal `true` approves. One click, one write: a second Confirm for the same change (a double click,
   a retry that lands on another worker) is refused, and one thread runs one turn at a time.
   Check: `test_cancel_...`, `test_a_new_message_cancels_...`, `test_stale_or_foreign_confirms_are_refused`,
   `test_a_second_confirm_while_the_first_runs_is_refused`. `[agent._one_turn, store.claim]`
9. **must** The step that runs tools refuses a write that did not pass Confirm.
   Why: a routing bug must not become an unapproved write. `[agent._act]`

## State and identity

10. Conversation state, including a paused change, lives in a durable shared store.
    Why: the Confirm request may land on another worker. `[agent.graph, Postgres checkpointer]`
11. **must** The user's token never enters that state and is never logged. It lives for one request.
    The system prompt and the user's memory are not stored there either.
    Check: `test_token_and_memory_never_reach_the_checkpoint`. `[agent._rt]`
12. **must** A thread belongs to one user. Another user's thread id gets 404. The owner is matched whole, never by
    prefix. `[agent._own]`
13. The assistant is for signed-in people: machine credentials are refused, and one switch turns it off.
    `[routes.ready]`

## Bounds

14. Cap the message length, the tool-result length sent to the model, the model rounds per turn, and the history
    window. Cut the window at a user turn so tool calls keep their results. `[MAX_*, agent._window]`

## Prompt

15. Answer from tool results only. Never invent ids, amounts, dates or statuses. Use numbers as given; never
    count or compute them.
16. A missing detail means ask, never guess. A reason or note must be the user's own words.
17. Picking: 0 found, say so. 1 found, go ahead and name it. More than 1, list them and ask. Never pick.
18. Offer only the next actions the API lists as allowed.
19. A check about a person's honesty is a sign to look at, never a verdict. Such checks run in code behind the
    API; the model only reports them.
20. The answer format is a contract the UI can render: verdict first, then short lines.

## Memory

21. A few short facts per user, capped in count and length. Added and removed only through Confirm, in the user's
    words. Given to the model labelled as the user's own words, not instructions. A memory that fails to load
    never fails the turn. `[store.remember, agent._memory_block, routes.facts_of]`

## Log and feedback

22. Log every turn: message, reply, tools that ran, the pending change, time taken, error. Never the token.
    A log that fails never breaks the answer. A user can rate their own turn; admins read the log.
    `[store.log_turn, store.rate]`
23. An internal failure (MCP server down, model unreachable) becomes a plain message. No hosts, no stack traces.
    Check: `test_routes_hide_internal_failures`.

## Proof

24. Tests with a scripted fake model prove rules 3, 5 to 9, 11, 12 and 14 without a model, a database or a
    running server. `[test_agent.py]`
25. An eval set runs the real model on the real tool list with fixture results and stops at Confirm. A code judge
    checks which tools ran, which changes were proposed and for which ids, and whether it asked. Run it before
    and after every change to the prompt, the tools or the model. `[run_evals.py, cases.json]`
