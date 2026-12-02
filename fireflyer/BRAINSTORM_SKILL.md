---
name: brainstorm
description: Grill the owner about a new Fireflyer feature request before any code — read what exists, sketch the idea, ask sharp numbered questions in rounds, and keep the answers in a plan file under docs/plans/. Use when the user brings a feature idea, asks for a "grill me" / quiz / brainstorm, or says "let's think about X first".
---

# Brainstorm a feature (grill me)

A feature request arrives as an idea, not a spec. This skill turns it into a
plan the owner has decided, one round of questions at a time. **Write no code
while you brainstorm.** The output is a file, `docs/plans/<feature>.md`, and
the owner's answers in it.

## 1. Learn what exists first

Before you ask anything, read the parts of the code and the spec the feature
touches: `architecture.md` (its section on the area), `CLAUDE.md`, the chart's
`spec.md`, and the modules themselves. Earlier plans are in `docs/plans/`. Read
the one for a near feature: its decisions still hold unless the owner changes
them.

Then write down, for yourself:

- **What already does part of it.** Name the function and file
  (`filters.py` `_contains`: `in` on a list column means "contains").
- **The gaps.** What the idea needs that the code refuses today, and why
  (`service: true` drops the column from `data.parquet`, so a role filter on
  it can't apply).
- **The conflicts.** Where the idea breaks an anti-goal in `CLAUDE.md` (no
  joins, no abstractions for the future, minimal UI) or an earlier decision.

A question the code answers is not a question. Answer it yourself and put it
in the plan as a fact.

## 2. Write the plan file

`docs/plans/<feature>.md`, in ASD-STE100 style (short sentences, one meaning
for each word). The shape:

```markdown
# Plan: <feature>

Status: **round 1 — questions open.**

## The idea
What the owner asked for, in your words, with a small example: sample data,
the YAML, an ASCII picture of the screen. Each round updates this section.

## What exists today
The parts that already do something, and the gaps. File and function names.

## Options            (only where there is a real fork)
Two or three ways, each with its cost, and the one you recommend and why.

## Decisions
| | decided |
|---|---|
(one row a decision, filled in from the answers)

## Concerns left
Risks the answers don't close yet (performance, security, a rule they break).

## Questions (round N)
1. **Short title.** The context in two or three sentences, with an example.
   The options. **Recommended:** the one you think is right, and why.

   A:

## Round N-1 (answered)
1. **Title.** A: <the owner's answer, word for word>. → <what it decides>.

## Out of scope
```

## 3. Ask sharp questions

A good question has **one decision**, a **concrete example** (real ids,
names, rows), the **options**, and **your recommendation** with the reason.
"How should X work?" is not a good question. "A unit moves from North to
South. Do its old orders move with it? Recommended: yes, because …" is.

Grill — don't only collect wishes:

- **Challenge the scope.** Ask what the smallest useful first phase is, and
  offer one. Say when part of the idea can wait.
- **Push on the hard cases:** null and Unknown, a rename, a delete, a cycle,
  a value that repeats, an empty result, a very large list, versions, groups
  (`group:dataset`), local / paths / portal modes, inline data.
- **Push on security:** who can see what, what a role filter can name, what
  reaches the browser, the URL, the activity log or the AI assistant.
- **Push on the UI:** where the control lives, what a click does, what is in
  the URL, icons over words (`CLAUDE.md` → UI style).
- **Push on cost:** what each render reads, and how it scales to the row
  limit.
- **Name contradictions** between answers ("answer 9 says *Other*, answer 16
  says *Unknown* — which?").

Put 8–16 questions in round 1, fewer in each round after. Order them by
weight: the forks that change everything else go first.

## 4. Show the round

Show the owner the questions in chat, short: the number, the title, the
choice in one line, your recommendation. Give the path of the plan file for
the full text. The owner answers in chat or in the file (`A:`), and can
answer some and skip others.

If one or two forks block every other question, ask them first with
`AskUserQuestion` (recommended option first, `preview` for YAML or a screen
sketch). Then write the round.

## 5. Record the answers, then the next round

- Copy each answer **word for word** after `A:`, then `→` what it decides.
- Move the answered round under `## Round N (answered)`. Fill the
  **Decisions** table and update **The idea** and **Concerns left**.
- The next round asks only what the answers opened or left unclear. Don't ask
  again what is decided.
- When an answer changes an earlier decision, say so and update every place
  it shows.

## 6. Finish

When no question is open:

1. Set the status: `**decided — ready to build**`.
2. Split the work into **phases**, each one useful alone. The first phase is
   the smallest one that works from end to end.
3. Put the items for later in `docs/plans/<feature>-todo.md`, and what the
   owner refused under **Out of scope**.
4. Ask the owner which phase to build. Build only when they say so. The usual
   rules then apply: a branch, the version and the CHANGELOG, `architecture.md`
   and the other docs in the same change.

`docs/plans/` is the owner's working folder. Don't commit it unless they ask.
