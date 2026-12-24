---
title: What is Business Agent Graph?
description: Learn what Business Agent Graph does and find the right path through the documentation.
group: start
order: 10
shortTitle: Introduction
lead:
  - "Business Agent Graph is a Python runtime for business workflows that people and AI agents can share. Define a process as a graph of nodes, the data each node reads and writes, and the actions an actor may take. The runtime validates edits, runs affected work, and returns a revisioned view filtered by the actor's grants."
  - "Start with a runnable workflow, then follow its path through business rules, actor permissions, agent access, and durable storage."
---

## What you can build

- **Human and agent workflows:** give each actor explicit field and action grants, then let them work on the same session.
- **Reactive business processes:** declare node dependencies so changed inputs can invalidate and recalculate affected results.
- **Multi-part workflows:** compose graphs that share fields while keeping actions and results attached to their own instances.
- **Durable executions:** store revisioned snapshots and events, then reopen an execution against its registered graph version.

The core is an asynchronous Python library. Optional adapters and examples add PostgreSQL, HTTP, React, and agent integrations.

## How to use these docs

1. Follow the [quickstart](./quickstart) and run it from a Python 3.12+ checkout.
2. Read [graphs](./graphs) and [sessions](./sessions) to understand how inputs, recomputation, permissions, and revisions fit together.
3. Choose among the [agent tools](./agent-tools), [persistence](./persistence), and [presentation](./presentation) guides for your application.
4. Use the [API reference](./api) when you need the public types and method signatures.

The application remains responsible for authenticating users, deriving each `Actor`'s grants, and checking ownership of executions.
