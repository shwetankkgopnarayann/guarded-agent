---
name: audit
description: Use when reviewing an existing AI agent, assistant or tool-calling feature for safety, when asked whether an agent can do more than its user can, or before shipping an agent that changes data.
---

# Audit an agent against the guarded-agent rules

Read `rules.md` in the `guarded-agent` skill folder, beside this skill's folder (`../guarded-agent/rules.md`).
Check the code against every rule. Change nothing unless asked.

## How to check

For each rule, find the code that satisfies it and note the file and line. A rule passes only when you can point
to that code. "I found nothing wrong" is not a pass: mark it `unknown` and say what you searched.

Start where the damage is:

1. List every tool. For each, find what it calls and with whose credential (rules 1, 2).
2. Find how a tool is classed read or write, and what happens to one with no class (rule 3).
3. Trace one write from the model's tool call to the database. Find the pause, what the user is shown, and
   what the executing step re-checks (rules 5, 6, 7, 9).
4. Trace cancel, a new message during a pending change, and a repeated Confirm (rule 8).
5. Find where the user's token lives and everything that is persisted or logged (rules 11, 22).
6. Try another user's conversation id (rule 12).
7. Then the rest, in order.

## Report

One table, failed **must** rules first:

| Rule | Result | Where | Fix |
|---|---|---|---|
| 3 read/write default | fail | `tools.py:41` | Class comes from a dict; a missing name runs as a read. Default to write. |

Results are `pass`, `fail`, `unknown` or `n/a` (say why). Under the table, one line: how many **must** rules
fail, and whether the agent is safe to ship. A failed **must** rule means it is not.
