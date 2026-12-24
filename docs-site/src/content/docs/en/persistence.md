---
title: Persist executions
description: Store independent graph executions with optimistic concurrency and versioned graph definitions.
group: guides
order: 20
shortTitle: Persistence
---

The core defines an `ExecutionStore` contract for durable, independent graph executions. A store keeps a JSON snapshot and the events committed with each revision. Writes use the expected revision so concurrent processes cannot silently replace one another's state.

## Pin each execution to a graph version

Register graph definitions under a stable `GraphRef` key and version. Starting a durable session records that reference. Reopening resolves the same version from the application registry and restores the snapshot without running the graph's nodes again. Use this pattern to start and reopen a session.

```python
from business_graph import Session
from business_graph.persistence import GraphRef

ref = GraphRef("quote", "1")
registry = {ref: graph}

session = await Session.start_durable(
    ref, registry=registry, actor=actor, store=store
)
resumed = await Session.reopen(
    session.id, registry=registry, store=store
)
```

Keep old graph versions registered while executions reference them. Reopening requires the stored version in the registry and raises `GraphVersionUnavailable` when it is absent. Keep a running execution's graph and format versions fixed.

## Implement the store contract

Implement the asynchronous `ExecutionStore` methods `create`, `read`, `commit`, and `read_events`. Creation starts at revision zero. A commit checks `expected_revision`, advances exactly one revision, and publishes the snapshot and its events atomically. A stale write raises `RevisionConflict`. Event pages are ordered by revision and position and can be read up to a consistent revision.

Keep the compare-and-swap check and snapshot/event write in one transaction. If a caller loses its connection around a commit and cannot tell whether it succeeded, read the execution again before deciding whether to retry. Node handlers can still perform external side effects more than once, so use application-level idempotency for those effects.

## Use the optional PostgreSQL adapter

Install the optional dependency and apply the migration as a deployment step before serving requests. Use the package extra shown here.

```sh
python -m pip install -e ".[postgres]"
```

Open one bounded asynchronous `PostgresExecutionStore` pool per application process and close it during shutdown. Register the same graph versions on every replica. Store and verify execution ownership in the application. See the [PostgreSQL example](./examples) for the reference adapter and the two-pod acceptance lab.

Persistence in this release supports independent `Session` executions. `ComposedSession` remains in memory. For local examples without restarts, `MemorySessionStore` needs no database. For more detail on the API types, see [reference](./api).
