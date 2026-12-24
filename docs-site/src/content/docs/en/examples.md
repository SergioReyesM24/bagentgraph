---
title: Practical examples
shortTitle: Examples
description: Build and run workflows, combine sessions, connect an agent, and persist independent executions.
group: guides
order: 40
---

This guide moves from a small graph to the runnable insurance, agent, and PostgreSQL examples in the repository. Install the package from the repository root before running them:

```sh
python -m pip install -e .
python examples/home_insurance.py
python examples/combined_insurance.py
python -m examples.agent_executions
```

The examples use fictional data. The Python core needs Python 3.12 or later. Web framework and cloud integrations are optional.

## Start with one graph

A graph declares its starting node and the fields each node reads. A node returns its outputs. The session runs automatic nodes and stops when it needs data or an authorized action.

```python
import asyncio

from business_graph import Actor, Graph, MemorySessionStore, Node, NodeResult, Session


async def greet(context):
    return NodeResult({"greeting": f"Hello, {context.inputs['name']}"})


async def main():
    graph = Graph(
        initial="greet",
        nodes=(Node("greet", greet, ("name",)),),
    )
    actor = Actor("reader")
    session = await Session.start(graph, actor=actor, store=MemorySessionStore())
    initial = await session.observe(actor=actor)
    completed = await session.provide_data(
        actor=actor,
        values={"name": "Ana"},
        expected_revision=initial.revision,
    )
    print(completed.data["greeting"])


asyncio.run(main())
```

`Session.start` returns a `Session` object. Call `observe` to read the current view, then pass its `revision` to every write. The snippet uses string field keys for a small graph. Permission-aware graphs use semantic `FieldRef` values and declare field validators. See [Graphs](./graphs) for graph definitions and [Sessions](./sessions) for revisions and actor permissions.

## Validate inputs and keep actions explicit

The complete [home insurance example](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/home_insurance.py) shows both a compact string-key graph and a semantic-field graph. It validates a property area, calculates a quote, and waits for `confirm_quote`. The customer supplies input. A separate actor with the action grant confirms the quote.

In a semantic graph, a `FieldRef` identifies a field by key, entity, and scope. Use the same reference wherever that exact field is shared. `Field` holds its validator, and `input_fields` marks which references callers may provide. Give actors only the grants the application has authenticated for them:

```python
from business_graph import Actor, FieldRef

AREA = FieldRef("property.area_m2", "property-1", "application")
PREMIUM = FieldRef("policy.premium_eur", "policy-1", "quote")

customer = Actor(
    "customer",
    read_fields={PREMIUM},
    write_fields={AREA},
)
```

For inputs that can change a node's result, set `safe_to_recompute=True` when running the node again is safe. Give nodes with externally visible effects their own idempotency strategy. See [Composition](./composition) for sharing data across graphs.

## Compose related workflows

Use `ComposedSession` when product workflows should share semantic fields while keeping their own progress and actions. Start the first graph, then attach another graph with `add_graph`. A shared `FieldRef` identifies one piece of session data. Each graph instance keeps a separate path and status.

The [combined insurance example](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/combined_insurance.py) demonstrates two patterns:

- Home and life products share an applicant's birth date, but their quotes and confirmations stay separate.
- A policy roster expands into one child graph per insured person. Removing a person from the roster removes that person's active child instance.

Composition uses in-memory sessions. Use an independent `Session` for PostgreSQL-backed executions. See [Persistence](./persistence).

## Connect an agent to executions

`ExecutionTools` gives an agent adapter provider-independent operations: `list_targets`, `start`, `discover`, `provide_data`, and `perform_action`. The application implements `ExecutionAccess` to apply ownership and graph grants on every call, then binds an authenticated `Actor` to the tools. Bind the actor's identity and permissions from application authentication and policy.

The [agent executions example](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/agent_executions.py) uses a deterministic agent with two independent workflows. Its JSON adapter converts each `{key, entity, scope}` object to `FieldRef` before calling `provide_data`. On `RevisionConflict`, discover the execution again and decide whether the intended change still makes sense at the new revision. The example leaves quote confirmation to a human.

For shared PostgreSQL storage and ownership checks, see [the durable agent example](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/durable_agent_postgres.py). For tool signatures and authorization boundaries, see [Agent tools](./agent-tools).

## Persist independent executions

Install the optional extra and create one bounded pool per application process:

```sh
python -m pip install -e ".[postgres]"
```

Call `await store.migrate()` as an explicit deployment step before serving requests. Register every graph using a stable `GraphRef` key and version. `Session.start_durable` pins that reference. `Session.reopen` restores the stored snapshot using the matching graph version from the registry and returns a session at the saved state. Close the pool during application shutdown. The [PostgreSQL guide](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/durable_postgres/README.md) covers ownership and migrations. The [two-pod lab](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/durable_pods/README.md) exercises recovery across pods.

On Windows, run an application that opens Psycopg's async pool with `asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`. Use application-level idempotency for node side effects when a caller may retry after a connection failure.

## Run the browser demo

The presentation example is an optional local adapter. Install its dependencies with `python -m pip install -e ".[demo]"`, start `examples.presentation.app` with Uvicorn, then install and run the frontend from `examples/presentation/frontend`. The full Windows commands, optional Azure OpenAI setup, and local inspector instructions are in the [presentation README](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/presentation/README.md) and the [Presentation guide](./presentation).
