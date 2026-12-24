# <img src="docs-site/src/assets/brand.svg" width="36" height="36" alt=""> BAgentGraph

**Business graphs for people and agents.**

Define business workflows as Python graphs and let people and agents work on the same session. Nodes declare the fields they read and produce. The runtime validates edits, recalculates affected results, and checks whether each action is available to the actor requesting it.

The reference demo combines home and life insurance. A shared field appears once, each product applies its own rules, and the user confirms each quote separately.

The [documentation site](docs-site/README.md) includes a quickstart, guides, and API reference in English and Spanish.

## Quick start

From a checkout with Python 3.12 or later:

```sh
python -m pip install -e .
python examples/home_insurance.py
python examples/combined_insurance.py
```

The distribution is named `bagentgraph` and the Python import is `business_graph`. Install the wheel from the [GitHub release](https://github.com/SergioReyesM24/bagentgraph/releases) or use a checkout to run the examples. The Python core runs without FastAPI, React, or cloud credentials. The [React demo](examples/presentation/README.md) includes setup instructions for the form, optional Azure chat, and local inspector.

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

## Let an agent operate independent executions

Run the [two-graph example](examples/agent_executions.py) from the repository root.

```sh
python -m examples.agent_executions
```

Construct `ExecutionTools(access, actor)` with an application-supplied `ExecutionAccess` and an authenticated actor. The access implementation lists authorized targets, starts authorized graphs, and resolves a session by ID under the actor's current access policy. The session applies its own field, action, and revision checks.

| Method | Use |
|---|---|
| `list_targets()` | List graphs the actor can start and executions it can access. |
| `start(graph_id)` | Start an independent execution and return its catalog, ID, and revision. |
| `discover(execution_id)` | Read the target's current status, editable fields, and available actions. |
| `provide_data(execution_id, changes, expected_revision=...)` | Supply values for semantic field references in the selected execution. |
| `perform_action(execution_id, name, expected_revision=...)` | Request an available action for the selected execution. |

Register these methods as functions in your agent provider's adapter. Bind the actor in application code and let the model provide the graph ID or execution ID and arguments. Convert structured field references to `FieldRef` before calling `provide_data`. If a write raises `RevisionConflict`, call `discover` for that execution and reevaluate the operation against the new revision. The example uses a deterministic agent and leaves quote confirmation to a human actor.

For an adapter that receives JSON function calls, declare a schema and bind a handler for each exposed name. For example, the `provide_data` handler can translate the JSON array of changes before forwarding it to the tools already bound to the authenticated actor.

```python
async def provide_data(execution_id, changes, expected_revision):
    values = {FieldRef(**change["ref"]): change["value"] for change in changes}
    return await tools.provide_data(execution_id, values, expected_revision=expected_revision)
```

In this example, `tools` is the application's `ExecutionTools` instance and `FieldRef` is imported from `business_graph`.

### Guide when the agent starts an execution

Include start guidance in the prompt configured by your application. For example:

> Use existing executions when the user refers to them. Start a new execution only when the user explicitly asks for one or when the application-defined workflow requires it. If the intended target is unclear, ask before starting. You can work with several authorized executions in the same request.

The prompt guides tool selection. For a strict restriction on creation, have the application filter startable graphs in `ExecutionAccess.catalog()` and enforce the same policy in `ExecutionAccess.start()`.

## Storage and deployment

The core includes an in-memory store for local use. To persist independent executions, supply an asynchronous `ExecutionStore` and register each graph under a stable key and version. The contract stores a JSON snapshot and its events in the same commit, checks the expected revision on writes, and supports consistent reads and paged event history. SQL and NoSQL implementations can use the same contract.

The optional PostgreSQL adapter provides a bounded asynchronous pool. Apply its migrations before serving traffic, open one pool per process, and register the same graph versions on each replica. `Session.reopen` loads the latest committed state and resolves the exact graph version without rerunning its nodes. See the [PostgreSQL adapter guide](examples/durable_postgres/README.md) and the [two-pod lab](examples/durable_pods/README.md).

The optional read-only viewer in the lab lists authorized executions and shows Activity, Graph, and Data in a side panel. It distinguishes tool attempts from committed changes and applies the operator's field permissions. The viewer runs from the examples in the checkout.

The HTTP demos use fictional data and local identities. The integrating application supplies authentication, ownership, database configuration, and application-level idempotency for external effects. Persistence in this release applies to independent executions. The composed-session example runs in memory.

## Development

See [Contributing](CONTRIBUTING.md) for test commands and [Security](SECURITY.md) for reporting guidance.

## License

This project is distributed under the [Apache License 2.0](LICENSE).
