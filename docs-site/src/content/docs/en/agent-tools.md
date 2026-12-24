---
title: Connect an AI agent
description: Expose authorized graph executions through provider-independent asynchronous tools.
group: guides
order: 10
shortTitle: Agent tools
---

`AgentToolSet` configures `discover`, `provide_data`, and `perform_action` together. Your application supplies the authenticated `Actor` and connects to the model provider.

This guide covers the development branch `main`. For the published wheel, see the [v0.2.0 agent integration guide](https://github.com/SergioReyesM24/bagentgraph/blob/v0.2.0/README.md#let-an-agent-operate-independent-executions).

## Configure the three tools

| Mode | Constructor | `execution_id` |
| --- | --- | --- |
| Your application selects the session | `AgentToolSet.for_session(session, actor=actor, presentation=presentation)` | Omitted from the schema and rejected at dispatch. |
| The agent selects the execution | `AgentToolSet.for_executions(access, actor=actor)` | Required on all three calls. Each call checks access to its target. |

Register `definitions()` in the provider's function format and pass the function name and decoded JSON object to the asynchronous `invoke()` method.

```python
from business_graph.agent_tools import AgentToolSet

fixed = AgentToolSet.for_session(session, actor=actor, presentation=presentation)
targeted = AgentToolSet.for_executions(access, actor=actor)

catalog = await fixed.invoke("discover", {})
updated = await targeted.invoke("provide_data", {
    "execution_id": execution_id,
    "expectedRevision": revision,
    "changes": [{"ref": {"key": "amount", "entity": "request", "scope": "input"}, "value": 120}],
})
```

An action takes `name` and `expectedRevision`. In a fixed composed session, it also takes the `instanceId` path from the catalog. For independent sessions, the action applies to the root instance. The existing Python APIs `AgentTools` and `ExecutionTools` remain available. Register `list_targets()` or `start(graph_id)` from `ExecutionTools` separately if the application allows those operations.

## Bind the application policy

Implement `ExecutionAccess` with three application-owned operations:

- `catalog(actor=...)` lists the graphs the actor may start and executions they may access.
- `start(graph_id, actor=...)` checks the graph grant and creates a session, or returns `None` if the graph is unavailable.
- `resolve(execution_id, actor=...)` checks access on every call and returns an execution, or `None` for an inaccessible or missing target.

Resolve the authenticated user's identity before creating an `Actor`. Set its action grants, readable fields, and writable fields from current application policy. Keep ownership checks in `ExecutionAccess`. A session ID identifies a resource, while the application's policy determines access.

Wrap an authorized session and its presentation configuration in `Execution`, then bind the adapter:

```python
from business_graph import FieldRef
from business_graph.agent_tools import ExecutionTools

AMOUNT = FieldRef("amount", "request", "input")

# `access` implements ExecutionAccess, and `actor` comes from application auth.
tools = ExecutionTools(access, actor)

targets = await tools.list_targets()
execution = await tools.start("quote@1")
execution_id = execution["sessionId"]
updated = await tools.provide_data(
    execution_id,
    {AMOUNT: 120},
    expected_revision=execution["revision"],
)
```

`ExecutionAccess.start` creates the session and returns `Execution(session, Presentation(...))`. The provider-specific adapter maps these asynchronous methods to tool or function calls. Convert structured field identities from JSON to `FieldRef` values before calling `provide_data`.

## Expose the operations

| Method | Purpose |
| --- | --- |
| `list_targets()` | List startable graphs and accessible executions. |
| `start(graph_id)` | Start one authorized graph and return its current catalog. |
| `discover(execution_id)` | Return status, revision, editable fields, actions, and issues. |
| `provide_data(execution_id, changes, expected_revision=...)` | Submit semantic field references with values. |
| `perform_action(execution_id, name, expected_revision=...)` | Request an action currently available to the actor. |

The returned catalog contains fields the actor may edit. The session also filters every observed view by the actor's field read grants. Actions are exposed only when available to the actor in the current state. The runtime validates values and rechecks action grants when applying an operation.

## Handle stale calls

Every write needs the revision returned by `start` or `discover`. If `RevisionConflict` is raised, call `discover` and reconsider the requested change using its new revision. Reconcile the human's or agent's intent against the current state before submitting a change or action again.

Put tool guidance in the prompt or application policy. An agent can reuse an execution when the user refers to it and start another under an explicit product rule. Enforce start restrictions in `ExecutionAccess.catalog` and `ExecutionAccess.start`.

See [examples](./examples) for a deterministic agent using two independent executions, and [sessions](./sessions) for the underlying revision and permission rules.
