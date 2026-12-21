# BAgentGraph

**Business graphs for people and agents.**

Define business workflows as Python graphs and let people and agents work on the same session. Nodes declare the fields they read and produce. The runtime validates edits, recalculates affected results, and checks whether each action is available to the actor requesting it.

The reference demo combines home and life insurance. A shared field appears once, each product applies its own rules, and the user confirms each quote separately.

## Quick start

From a checkout with Python 3.12 or later:

```sh
python -m pip install -e .
python examples/home_insurance.py
python examples/combined_insurance.py
```

The distribution is named `bagentgraph` and the Python import is `business_graph`. Install from this checkout for v0.1. The Python core runs without FastAPI, React, or cloud credentials. The [React demo](examples/presentation/README.md) includes setup instructions for the form, optional Azure chat, and local inspector.

## Define and run a workflow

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

For permission-aware fields, use `Field` and `FieldRef` with an explicit entity and scope. The [combined example](examples/combined_insurance.py) shows how a `ComposedSession` shares compatible inputs while keeping product actions and results separate. The [inspection API](src/business_graph/inspection.py) exports JSON and Mermaid from the same structural projection. Session history records events with their committed revision.

## Scope of v0.1

The reference store is in memory. The HTTP demo uses fictional data, listens on loopback, and assigns a local actor. A deployed application must supply its own authentication, access rules, and persistent storage. The revision check prevents concurrent overwrites. External side effects require their own idempotency guarantees.

## Development

See [Contributing](CONTRIBUTING.md) for test commands and [Security](SECURITY.md) for reporting guidance.

## License

This project is distributed under the [Apache License 2.0](LICENSE).
