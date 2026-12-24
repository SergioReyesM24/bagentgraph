---
title: Quickstart
description: Install Business Agent Graph and run your first permission-aware workflow.
group: start
order: 20
shortTitle: Quickstart
---

This quickstart builds a small workflow that accepts a person's name and produces a greeting. It uses semantic field references, field validation, and an actor with explicit read and write grants.

## Install

Use Python 3.12 or later. From a checkout of the repository, install the package in editable mode:

```sh
git clone https://github.com/SergioReyesM24/bagentgraph.git
cd bagentgraph
python -m pip install -e .
```

## Define the graph

Save this as `quickstart.py` in the repository root:

```python
import asyncio

from business_graph import (
    Actor, Field, FieldRef, Graph, MemorySessionStore, Node, NodeContext,
    NodeResult, Session,
)

NAME = FieldRef("person.name", "applicant", "application")
GREETING = FieldRef("person.greeting", "applicant", "result")


def require_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Enter a nonempty name")
    return value.strip()


async def greet(context: NodeContext) -> NodeResult:
    return NodeResult({GREETING: f"Hello, {context.inputs[NAME]}!"})


async def main() -> None:
    graph = Graph(
        initial="greet",
        fields=(Field(NAME.key, require_name), Field(GREETING.key, str)),
        input_fields=(NAME,),
        nodes=(
            Node(
                "greet", greet, inputs=(NAME,), outputs=(GREETING,),
                safe_to_recompute=True,
            ),
        ),
    )
    actor = Actor(
        "reader",
        read_fields={NAME, GREETING},
        write_fields={NAME},
    )
    session = await Session.start(
        graph, actor=actor, store=MemorySessionStore()
    )

    view = await session.observe(actor=actor)
    result = await session.provide_data(
        actor=actor,
        values={NAME: "Ana"},
        expected_revision=view.revision,
    )
    print(result.data[GREETING])


asyncio.run(main())
```

Run it with:

```sh
python quickstart.py
```

The output is `Hello, Ana!`. At startup the session waits for `NAME`. Supplying it validates the value, runs `greet`, and advances the session revision. This node only formats a string, so it is safe to recompute. Mark a node this way only when repeating its work is safe.

## What the code declares

- `FieldRef` identifies a field by key, entity, and scope. The same key can describe different fields when its entity or scope differs.
- `Field` normalizes or rejects values before they enter the workflow.
- `Node` declares its inputs and outputs. Its handler receives only the declared input projection.
- `Actor` grants access to specific fields. The runtime filters returned data and checks writes against these grants.
- `expected_revision` makes a write conditional on the state the caller observed. If another write has advanced the session, the runtime raises `RevisionConflict`.

The example creates an in-memory session, so its state lasts only as long as that store. For the complete execution model, continue to [graphs](./graphs) and [sessions](./sessions). For an HTTP form, agent adapter, or durable store, see the guides for [presentation](./presentation), [agent tools](./agent-tools), and [persistence](./persistence).
