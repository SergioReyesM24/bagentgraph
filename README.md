# <img src="docs-site/src/assets/brand.svg" width="36" height="36" alt=""> BAgentGraph

BAgentGraph is an asynchronous Python library that lets an LLM agent interact with workflows defined as graphs. Your application registers function tools with the model and invokes the selected tool with the application's actor. The graph validates inputs, recalculates dependent results, and checks which actions the actor can run.

- `discover` reads the actor's visible fields, available actions, and current revision.
- `provide_data` supplies field values and returns the updated view.
- `perform_action` runs an available action for the actor. Both write tools require the current revision.

The [reference demo](examples/presentation/README.md) shares a home and life insurance application between chat and a form. The chat can supply the birth date or home area, and the user confirms each quote in the form. The optional Azure OpenAI adapter sends tool results back to the model so it can continue the turn and reply.

The [documentation site](docs-site/README.md) includes a quickstart, guides, and API reference in English and Spanish.

## Quick start

From a checkout with Python 3.12 or later:

```sh
python -m pip install -e .
python examples/home_insurance.py
python examples/combined_insurance.py
```

The distribution is named `bagentgraph` and the Python import is `business_graph`. Install the wheel from the [GitHub release](https://github.com/SergioReyesM24/bagentgraph/releases) or use a checkout to run the examples. The Python core runs without FastAPI, React, or cloud credentials. The [React demo](examples/presentation/README.md) includes setup instructions for the form, optional Azure chat, and local inspector.

## Follow a batched chat update

The user enters **Nací el 1945-05-01 y la vivienda tiene 140 m²**. One tool call saves both values. The animation recreates the verified tool trace with a stylized chat, an illustrative reply, and a simplified view of the Home, Life, and Group Policy definitions. The camera follows the write to the two input fields. The overview includes conditional paths and the three insured-person instances created by the demo.

![Animated reconstruction of a chat that saves a birth date and home area. The camera moves from the Home, Life, and Group Policy branches to the two fields written by provide_data. Both values appear in the form at revision 4.](docs/assets/insurance-chat.gif)

Run the [trace script](docs/assets/insurance-trace.py) from the repository root after installing the library as shown above. It starts the same demo graphs and actor in memory, then submits both values directly through the tools.

```sh
python -c "import runpy; runpy.run_path('docs/assets/insurance-trace.py', run_name='__main__')"
```

The built-in deterministic chat handles one field per message. The replay script supplies both fields in one call using the same tool schema. See the [React and Azure OpenAI setup](examples/presentation/README.md#chat-compartido-y-azure-openai).

```text
discover({})
→ revision 3, writable fields person.birth_date and property.area_m2

provide_data({
  "expectedRevision": 3,
  "changes": [
    {"ref": {"key": "person.birth_date", "entity": "Ana", "scope": "application"}, "value": "1945-05-01"},
    {"ref": {"key": "property.area_m2", "entity": "home", "scope": "application"}, "value": 140}
  ]
})
→ revision 4, person.birth_date = "1945-05-01", property.area_m2 = 140
```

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

The [two-graph example](examples/agent_executions.py) uses a deterministic script to start a quote and a review, supply data to both, and run the review's `triage` action. It also recovers from a stale quote revision after a customer edit, then confirms the quote as the customer. Run it from the repository root.

```sh
python -m examples.agent_executions
```

`AgentToolSet` is available from the `main` checkout. For the published wheel, see the [v0.2.0 agent integration guide](https://github.com/SergioReyesM24/bagentgraph/blob/v0.2.0/README.md#let-an-agent-operate-independent-executions).

It configures `discover`, `provide_data`, and `perform_action` for one of two modes. Use `for_session(session, actor=..., presentation=...)` when your application has selected the session. Use `for_executions(access, actor=...)` when the agent supplies `execution_id` on each call. The `actor` comes from your application in both modes.

```python
from business_graph.agent_tools import AgentToolSet

tools = AgentToolSet.for_executions(access, actor=actor)
definitions = tools.definitions()  # Register these in the provider's function format.
catalog = await tools.invoke("discover", {"execution_id": execution_id})
```

Pass the function name and decoded JSON arguments to `invoke()`. Writes require `expectedRevision`. If a write raises `RevisionConflict`, use `discover` on the same target and reconsider the change. The existing `AgentTools` and `ExecutionTools` Python APIs remain available, including `list_targets()` and `start(graph_id)` on `ExecutionTools`. Register those separately if your agent needs to find or start executions. See the [agent tools guide](docs-site/src/content/docs/en/agent-tools.md) for both modes and their argument schemas.

### Guide when the agent starts an execution

Include start guidance in the prompt configured by your application. For example:

> Use existing executions when the user refers to them. Start a new execution only when the user explicitly asks for one or when the application-defined workflow requires it. If the intended target is unclear, ask before starting. You can work with several authorized executions in the same request.

The prompt guides tool selection. For a strict restriction on creation, have the application filter startable graphs in `ExecutionAccess.catalog()` and enforce the same policy in `ExecutionAccess.start()`.

## Storage and deployment

The core includes an in-memory store for local use. To persist independent executions, supply an asynchronous `ExecutionStore` and register each graph under a stable key and version. The contract stores a JSON snapshot and its events in the same commit, checks the expected revision on writes, and supports consistent reads and paged event history. SQL and NoSQL implementations can use the same contract.

The optional PostgreSQL adapter provides a bounded asynchronous pool. Apply its migrations before serving traffic, open one pool per process, and register the same graph versions on each replica. `Session.reopen` loads the latest committed state and resolves the exact graph version without rerunning its nodes. See the [PostgreSQL adapter guide](examples/durable_postgres/README.md) and the [two-pod lab](examples/durable_pods/README.md).

Install the `viewer` extra from a wheel built with the frontend. Set `BAGENTGRAPH_DATABASE_URL` to a PostgreSQL role with SELECT access to the migrated execution, event, and visual catalog tables. Run `bagentgraph ui` and open `http://127.0.0.1:8766`.

The local viewer shows the graphs and executions visible to the PostgreSQL role. Use PostgreSQL row policies when the role should see only some rows. Saved field values, field labels in the graph, and field activity require an explicit allowlist in `BAGENTGRAPH_VIEWER_READ_FIELDS`, a JSON array of objects with `key`, `entity`, and `scope`. The executor publishes visual versions through `PostgresExecutionStore.publish_graph()`. Committed activity remains available when a historical version has no published topology.

### Share the viewer

Install the wheel with `python -m pip install "path/to/bagentgraph-VERSION-py3-none-any.whl[viewer]"`. On the writer, run `await store.migrate()` and publish the original definitions with `await store.publish_graphs(registry)`, where the registry is keyed by `GraphRef`. The application owns the relation that maps each execution ID to its owner and records the mapping with execution creation.

Run `bagentgraph ui --shared-config viewer.json` to enable HTTP Basic authentication with an operator-managed file. For remote access, terminate HTTPS at a reverse proxy that forwards `Authorization` and uses `127.0.0.1` as the upstream Host. The CLI listener stays on loopback.

The JSON file requires `ownership_relation` and `users`. The ownership relation, resolved in the PostgreSQL search path, exposes `execution_id` and `owner_id`. Each username maps to an object with:

- `password_sha256`, the 64-character hexadecimal SHA-256 digest of a randomly generated password. Generate each password from at least 32 random bytes and distribute it privately.
- `owner`, the matching owner ID.
- `graphs`, an explicit array of `{"key": "...", "version": "..."}` references.
- `read_fields`, an explicit array of `{"key": "...", "entity": "...", "scope": "..."}` references.

Empty permission arrays grant no access of that kind. Shared mode exposes a field only when the exact published graph version declares it and the user has permission. If a historical version lacks its definition, the authorized owner can still consult the execution and non-field events. Restart the viewer to apply changes to the identity file.

The viewer's PostgreSQL role needs SELECT on the store tables and the ownership relation. To record optional attempts, run `await migrate_traces(store)` from `business_graph.postgres_activity` on the writer and attach `PostgresActivitySink(store)` to `ExecutionTools`. Grant the viewer SELECT on `bagentgraph_tool_activity` and start it with `--attempts`. Committed events remain the source for revisions. The optional sink stores attempt metadata separately.

The HTTP demos use fictional data and local identities. The integrating application supplies authentication, ownership, database configuration, and application-level idempotency for external effects. Persistence in this release applies to independent executions. The composed-session example runs in memory.

## Development

To build the viewer wheel from a checkout, run `npm ci` and `npm run build:viewer` in `examples/presentation/frontend`, then run `python -m build --wheel` at the repository root. The installed wheel serves the compiled frontend and API from the same origin and runs with Python and PostgreSQL.

See [Contributing](CONTRIBUTING.md) for test commands and [Security](SECURITY.md) for reporting guidance.

## License

This project is distributed under the [Apache License 2.0](LICENSE).
