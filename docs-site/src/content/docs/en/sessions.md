---
title: Sessions, actors, and revisions
description: Run a graph, apply permission-checked changes, and handle concurrent writes safely.
group: concepts
order: 20
shortTitle: Sessions
---

A `Session` runs a graph against mutable workflow state. It advances automatic nodes until it needs input, reaches an action, completes, or fails. The session stores its current revision so each caller can make changes against a state it has observed.

## Start and observe

```python
session = await Session.start(
    graph,
    actor=actor,
    store=MemorySessionStore(),
)
view = await session.observe(actor=actor)
```

`observe` returns a `SessionView` with its `id`, `revision`, `status`, current node, wait reason, available actions, and data visible to this actor. The status is `WAITING`, `COMPLETED`, or `FAILED`. A waiting session can be waiting for data, an action, retry, review, or child graphs.

`MemorySessionStore` keeps state in the current process for local use and examples. For durable independent executions, use an `ExecutionStore` as described in [persistence](./persistence).

## Apply input changes

Use the revision from the view when providing data:

```python
updated = await session.provide_data(
    actor=actor,
    values={AREA: 120},
    expected_revision=view.revision,
)
```

In a semantic graph, values must reference declared input fields. The session validates them and checks that the actor has write grants. The view filters data by read grants and lists only fields that actor can edit. The application creates the actor from its authenticated identity and current policy. `Actor` carries those grants into the session.

When input changes, the runtime uses declared dependencies to invalidate affected node results and decisions, then advances the graph using the new data. Unaffected cached results can be reused. A previously run node that cannot be recomputed safely pauses for the reserved `review` action. Grant that action only to actors allowed to review the work.

## Perform an available action

Actions belong to nodes and are exposed only while that node is waiting for an action and the actor has the matching grant:

```python
confirmed = await session.perform_action(
    actor=actor,
    action="confirm_quote",
    expected_revision=updated.revision,
)
```

The runtime rechecks availability and authorization for each call. A stale revision raises `RevisionConflict` before the action is checked. With a current revision, an ungranted or unavailable action raises `ActionUnavailable`. A handler can raise `RetryableNodeError` for a transient failure when retrying the handler is safe. The session then waits for an authorized retry.

## Handle revision conflicts

Each committed mutation advances the revision. If two callers start from the same revision, the first commit wins and the second receives `RevisionConflict` with the expected and current revisions. For example, handle a conflict by reading the session again and reconsidering the operation against the new state.

```python
try:
    updated = await session.provide_data(
        actor=actor, values=changes, expected_revision=view.revision
    )
except RevisionConflict:
    view = await session.observe(actor=actor)
    # Reconcile the user's intent with the current view before writing again.
```

The revision check prevents stale state from overwriting a newer commit. External work performed inside a node remains outside that transaction. Use application-level idempotency for external effects.

`session.events()` returns paged event metadata. `session.inspect()` returns a structural graph projection for runtime or definition inspection. See the [API reference](./api) for method signatures and [agent tools](./agent-tools) for a provider-independent way to expose session operations.
