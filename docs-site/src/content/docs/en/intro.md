---
title: What is Business Agent Graph?
description: Run Python graphs with field-level permissions, dependency-based recomputation, and revisioned sessions.
group: start
order: 10
shortTitle: Introduction
lead:
  - "Business Agent Graph is an asynchronous Python library for running workflows defined as graphs. Each node declares which fields it reads and writes. Each session tracks field values, available actions, and a revision that callers use when submitting changes."
---

## What the runtime does

- Validate input changes and recalculate dependent results when the affected nodes are safe to rerun. [Graphs](./graphs)
- Apply field and action grants to each request. Reject writes submitted with a stale revision. [Sessions](./sessions)
- Share fields between graphs and track the actions and results of each instance. [Composition](./composition)
- Store snapshots and events by revision. Reopen an execution using its registered graph version. [Persistence](./persistence)

The application authenticates users, sets each `Actor`'s grants, and checks who can access each execution. [Agent tools](./agent-tools)
