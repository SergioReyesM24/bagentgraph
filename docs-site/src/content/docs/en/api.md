---
title: API reference
description: Find the public Python types, session operations, and optional integration modules.
group: reference
order: 10
shortTitle: API reference
---

The distribution is named `bagentgraph`. Import the core API from `business_graph`. The core requires Python 3.12 or later. Web frameworks, databases, and model-provider integrations are optional.

## Core exports

The package root exports these types and errors:

| Area | Public names |
| --- | --- |
| Graph definition | `Graph`, `GraphBuilder`, `Node`, `NodeContext`, `NodeResult`, `Transition`, `Expansion` |
| Fields | `Field`, `FieldRef`, `InvalidInput` |
| Actors and sessions | `Actor`, `Session`, `SessionView`, `MemorySessionStore`, `RevisionConflict`, `ActionUnavailable` |
| Composition | `ComposedSession`, `ComposedView`, `InstanceId` |
| Execution state | `Status`, `WaitReason`, `RetryableNodeError` |

## Common operations

| Type | Operation | Description |
| --- | --- | --- |
| `Session` | `start(graph, *, actor, store)` | Create an independent session and advance automatic work. |
| `Session` | `observe(*, actor)` | Read a permission-filtered `SessionView`. |
| `Session` | `provide_data(*, actor, values, expected_revision)` | Validate and apply declared input values. |
| `Session` | `perform_action(*, actor, action, expected_revision)` | Perform an action available in the current state. |
| `Session` | `events(*, after=None, through=None, limit=50)` | Read a page of event metadata. |
| `Session` | `inspect(*, definition=False)` | Inspect the runtime state or static definition. |
| `ComposedSession` | `start(graph, *, instance_id, actor, store)` | Start a composition with one root instance. |
| `ComposedSession` | `add_graph(graph, *, instance_id, actor, expected_revision)` | Add an independent graph instance. |
| `ComposedSession` | `perform_action(*, instance_id, actor, action, expected_revision)` | Perform an action on a selected instance path. |

Every session write requires `expected_revision`. `RevisionConflict` means the state changed since the caller observed it. `InvalidInput` means a value or reference is invalid. `ActionUnavailable` means the requested edit or action is unavailable to that actor in the current state.

## Optional modules

| Module | Public API | Use |
| --- | --- | --- |
| `business_graph.agent_tools` | `AgentToolSet`, `ExecutionAccess`, `Execution`, `ExecutionTools`, `AgentTools` | Configure provider-neutral definitions and dispatch for fixed or explicitly selected executions. |
| `business_graph.persistence` | `ExecutionStore`, `ExecutionRecord`, `EventRecord`, `EventCursor`, `GraphRef`, `GraphVersionUnavailable` | Implement durable storage and graph-version registration. |
| `business_graph.postgres` | `PostgresExecutionStore` | Optional PostgreSQL execution and event store. Install with `bagentgraph[postgres]`. |
| `business_graph.presentation` | `Presentation`, `FieldPresentation`, `present` | Format an authorized view as a JSON-friendly document. |
| `business_graph.inspection` | `describe_graph`, `inspect_session`, `to_mermaid` | Project graph structure and render the projection as Mermaid. |

Some optional integration APIs live in modules alongside the core `business_graph` exports. Read the [agent tools](./agent-tools), [persistence](./persistence), and [presentation](./presentation) guides for their adapter contracts. The implementation and type annotations are the source of truth for current signatures.
