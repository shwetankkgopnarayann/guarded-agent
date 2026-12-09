---
name: add-tool
description: Use when giving an existing guarded agent a new ability, exposing another API route to the assistant, or adding or changing an MCP tool that the agent calls.
---

# Add a tool to a guarded agent

A tool is one thin call to the app's API with the caller's own credential. The rules are in `rules.md` in the
`guarded-agent` skill folder, beside this skill's folder (`../guarded-agent/rules.md`). Rules 1 to 4 and 7 apply
here.

Do the steps in order. Each one names its check.

1. **The API route comes first.** It must exist and check rights itself. If it does not, build that before the
   tool. Never put a rights check in the tool.
   Check: a user without the right gets 403 from the route, with no agent involved.
2. **Write the tool as one call.** No database access, no second API call to "help", no argument that says who
   the user is.
3. **Mark it.** Read only if it changes nothing at all: no row, no email, no status. Otherwise write. Use the
   destructive mark when it cannot be undone. When unsure, it is a write.
4. **Write the description for the model.** Say what comes back, which ids it needs and which tool gives them,
   and what must never be invented ("reason: the user's own words").
5. **For a write, add its Confirm line.** Build it from the arguments: the verb, the target's id, the amounts.
   Check: a test asserts the exact line for sample arguments.
6. **Touch the prompt only if the model needs a rule** it cannot get from the description, such as "ask for the
   reason, never write one".
7. **Update the tool-list test.** Add the name to the read set or the write set, and assert the route it hits.
8. **Add eval cases.** At least one where the tool should be used. For a write, also one where a detail is
   missing and the model must ask.
   Check: run the evals before and after. The pass count must not drop.
