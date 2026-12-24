---
title: Troubleshooting
shortTitle: Troubleshooting
description: Diagnose installation, permissions, revisions, graph failures, and durable storage issues.
group: reference
order: 20
---

Start by reading the current session view. It reports the revision, status, node, wait reason, missing inputs, available actions, visible data, and any safe diagnostic:

```python
view = await session.observe(actor=actor)
print(view.status, view.waiting_for, view.missing_inputs, view.actions, view.diagnostic)
```

Use `status` and `waiting_for` together. `WAITING` describes several waits: data, an action, a retry, review, or child graphs. `COMPLETED` means graph execution has finished. `FAILED` includes a diagnostic when execution stops because of an error.

## Installation and imports

| Symptom | Likely cause | What to check |
|---|---|---|
| `ModuleNotFoundError: business_graph` | The distribution is not installed in the active Python environment. | Install it from the repository root with `python -m pip install -e .`, then run the example with that Python executable. |
| `ModuleNotFoundError: fastapi`, `uvicorn`, or `psycopg` | An optional integration extra is missing. | Install `.[demo]` for the HTTP demo, `.[azure]` for Azure chat, or `.[postgres]` for PostgreSQL. |
| Syntax errors on `class C[T]` or `type Name = ...` | The project requires Python 3.12 or newer. | Check `python --version` and create the environment with Python 3.12+. |
| An example cannot find its package or files | It was launched from another directory. | Run checkout examples from the repository root after installing the package. |

Use `business_graph` for imports and install the distribution as `bagentgraph`. The core needs Python 3.12 or later. FastAPI, React, Azure credentials, and PostgreSQL are optional integrations.

## Missing data or invisible fields

When `waiting_for` is `DATA`, inspect `missing_inputs`. Supply only declared inputs. A permission-aware graph accepts semantic `FieldRef` values. Each reference includes `key`, `entity`, and `scope`: changing any part identifies a different field.

For semantic graphs, grant `write_fields` for inputs the actor should edit and `read_fields` for values the actor should receive in `SessionView.data`. The presentation layer uses write grants to mark declared inputs as editable. Add read grants for derived results the actor should see. Build the `Actor` from the application's authenticated identity and policy.

When the graph waits for an action, submit an advertised action. When it waits for child graphs (`CHILDREN`), operate the indicated child instances until the parent can continue.

## `InvalidInput` while providing data

Check these common causes:

- The submitted key must match a declared graph input.
- A semantic field reference has the wrong key, entity, or scope.
- The value fails the declared `Field` validator or a business rule in a node.
- A simple graph accepts only fields declared by its current node.

Field validators normalize and validate input before the session commits it. A semantic node can raise `InvalidInput` for a business rule. When its declared inputs can be corrected, the view returns to `WAITING` with `diagnostic == "invalid_business_input"`. Correct the indicated input and submit it at the current revision. A node with `business_validation_failed` needs a graph definition or input path that offers an editable input for the error.

## `ActionUnavailable` or no available action

An action is available only when the session is waiting at its node and the actor has the matching action grant. Read the latest view's `actions`, then check the node's action name and `Actor.actions`. For a composed session, also pass the instance path that advertised the action.

With `ExecutionTools`, the application can also return this error when a graph or execution is absent or the actor lacks access. Recheck the actor's application-level grants and `ExecutionAccess` policy. The response presents missing and inaccessible targets alike, protecting the existence of inaccessible executions.

## `RevisionConflict` after a write

Each successful write advances the revision. A concurrent caller can commit between your read and write, so a request using the old `expected_revision` raises `RevisionConflict` with `expected` and `actual` values.

Read or discover the execution again, show the current data to the caller if needed, and reevaluate the intended change against the new revision before submitting it. The newer state may have changed the meaning of the old write. The presentation API returns HTTP 409 with the current view for this case.

## A session is `FAILED`

Use the view's diagnostic to identify the class of problem. Common values include: `node_execution_failed` (a node raised an unexpected exception), `invalid_node_result_or_guard` (a result or transition guard failed), `no_eligible_transition`, `ambiguous_transition`, `business_validation_failed`, and `automatic_step_limit`.

The session view provides a safe diagnostic for node failures. Use application logs and node-level observability to inspect internal exceptions and tracebacks. Correct the graph or external dependency, then handle the failed execution through application policy. A failed session stays failed until the application starts a new one.

For a known transient failure, raise `RetryableNodeError` when repeating that node is safe. The session then waits for the reserved `retry` action. Grant `retry` and any action required by that node to the actor allowed to request it. Reserve retries for idempotent operations or nodes whose external effects can be safely repeated.

## PostgreSQL and process restarts

- Install `.[postgres]` and open the pool with `async with PostgresExecutionStore(dsn) as store` so the pool starts and closes with the application.
- Apply the schema explicitly in deployment with `await store.migrate()` before serving traffic.
- Reopen with the registry entry for the exact stored `GraphRef` key and version. A missing version cannot be substituted silently.
- Keep one pool per process. Use a shared database when replicas must reopen the same executions.
- On Windows, start the Psycopg async pool under `asyncio.SelectorEventLoop` using `asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`.

`MemorySessionStore` is local to one event loop and loses data when its process stops. PostgreSQL persistence in this release supports independent `Session` executions. `ComposedSession` uses in-memory storage. A network failure around commit can leave the caller unsure whether a write finished. Read the execution again before deciding what to do, and use application-level idempotency for external effects.

For demo-specific Azure configuration, frontend setup, and inspection routes, see [Presentation](./presentation). For the API and public exception types, see [API reference](./api).
