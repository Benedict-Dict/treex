# Documentation guide
<!-- kit-version: 0.15.0 -->

How to record knowledge about the project. After editing docs, run `.githooks/check-docs.sh` if it exists: it checks size limits, headers and the doc map.

## Where things go
| Place | Holds | An entry leaves when |
|---|---|---|
| `docs/notes.md` | caveats, agreements, deferred work that fits one line | the work is done or the entry is outdated |
| `docs/decisions.md` | what was chosen, why, what was rejected | it is replaced or moves to a topic doc |
| `docs/specs/<task-name>.md` | one deferred task, everything about it | the task is done or dropped |
| `docs/<topic>.md` | one topic | the doc is outdated |

- Create decisions, specs and topic docs only when there is something to put in them. A task that is done right away needs no spec.
- Rewrite or delete outdated text instead of adding to it: Git keeps the history.

## Wording
This covers every doc except `AGENTS.md` and this guide, which are instructions.
- Leave out the user, the agent and their agreements. State the rule, the condition or the decision itself.
- Remove only the actor. Keep the meaning and the strictness: a required step stays required.
- Never add a condition, a number or a reason that was not given. If there is no exact condition, keep it general, such as "when needed".
- If an entry makes no sense without its reason and the reason is unknown, ask for it.
- If it matters who performs an action, it is a working rule: propose it for "Project rules" in `AGENTS.md`.
- Users of the product and terms of external APIs are part of the project and stay.

## Notes: `docs/notes.md`
- Deferred: what to do and when to come back to it. If it needs more than that, propose a spec and leave no copy here.
- If missing a decision could cause harm, put the constraint under Caveats and link to the decision: `decisions.md` is not read every session.

## Decisions: `docs/decisions.md`
Create it with the first decision, after approval:
```
# Decisions

- Purpose: what was chosen in this project, why, and what was rejected.
- Read when: changing behavior or architecture, or proposing an alternative to how something works.
- Update when: a decision is made, replaced or moved to a topic doc.
- Size limit: 150 lines
- Related: [notes.md](notes.md)

## <Topic>
- [YYYY-MM-DD] What was chosen. Why. Rejected: the alternative and the reason.
```
Work that is not done yet is not a decision: it goes to Deferred or a spec.

## Specs: `docs/specs/<task-name>.md`
One file per deferred task, named after it in kebab-case, directly in `docs/specs/`. Everything about the task goes into that file.

```
# <Task name>

- Status: deferred
- Return when: <a date, an event or a condition>
- Size limit: 150 lines

## Goal
<What should be true when the task is done, and why it matters.>

## Scope
<What is included and what is not.>

## Context
<Facts, links and findings with their dates.>

## Open questions
- <question>

## Tasks
- [ ] <task>

## Done when
- <a check that shows the result>
```
Status, size limit, Goal and Scope are required. Delete the parts that have nothing to say.

Status is one of: `deferred`, `in progress`, `done`, `dropped - <reason>`.

1. **Create.** Propose the file name, goal and scope, and create the spec after approval. The `docs/specs/` row in the doc map covers every spec.
2. **Work.** Check the facts against the current code and settle the open questions. Set `in progress` and tick the tasks as they are finished.
3. **Close, in two commits**, so that the final version stays in the history:
   1. Set `done` or `dropped - <reason>` and move what stays useful to `decisions.md`, `notes.md` or a topic doc. Commit this, with the last changes of the task if there are any. The message says that the spec is completed or dropped.
   2. Only then delete the file and any links to it, in a separate commit that contains nothing else.

## Topic doc header (required)
Every topic doc starts with a title and this bullet list:
```
- Purpose: one line
- Read when: a concrete trigger
- Update when: a concrete trigger
- Size limit: N lines
- Related: links to other docs (links, not copies)
```

## Overflow rule
Use it when a doc reaches its size limit or an entry does not fit. `AGENTS.md` and `docs/notes.md` together stay within 300 lines, because both are read every session.
1. Compress: remove outdated entries, merge duplicates, shorten the wording without losing meaning.
2. If it still does not fit, name the item and why it matters, and propose moving a topic to its own doc (see "Promotion") or raising the limit to N lines.
3. Wait for the choice. Until then, keep the item in the chat reply so it is not lost.

## Promotion
A topic gets its own doc when the Overflow rule leads to it, when 3 or more notes share the topic, or on request. A topic doc that outgrows its limit is split the same way.
1. Propose the file name, purpose, "read when", outline, size limit and the entries that would move. Wait for approval.
2. Create the doc with the header and move the entries. Leave at most a one-line pointer.
3. Add a row to the doc map in `AGENTS.md`.
