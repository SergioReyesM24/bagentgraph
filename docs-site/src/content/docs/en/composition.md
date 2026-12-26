---
title: Compose graph instances
description: Combine independent business workflows, share semantic inputs, and create child graphs from a roster.
group: concepts
order: 30
shortTitle: Composition
---

Use `ComposedSession` when one business process contains multiple graph instances that should share inputs but keep their own progress and actions. A composition has one session revision and a view for each instance.

## Share an input across products

Each graph declares its own inputs and outputs. If two graphs use the same `FieldRef`, the composition stores that input once and supplies it to both graphs. Reuse the same `Field` definition object in each graph that shares a reference.

Start the first instance and add another one under a distinct ID:

```python
session = await ComposedSession.start(
    home_graph,
    instance_id="home",
    actor=actor,
    store=MemorySessionStore(),
)
view = await session.add_graph(
    life_graph,
    instance_id="life",
    actor=actor,
    expected_revision=0,
)
```

Shared inputs use the normal session edit path:

```python
view = await session.provide_data(
    actor=actor,
    values={BIRTH_DATE: "1985-05-01"},
    expected_revision=view.revision,
)
```

The composition validates each field once and checks the actor's write grant. It then advances every affected instance. Each instance retains its own results, status, and available actions, while all mutations share the composition revision.

## Target an instance action

Pass the instance path to perform an action. A top-level instance uses a one-part tuple:

```python
view = await session.perform_action(
    instance_id=("home",),
    actor=actor,
    action="confirm_quote",
    expected_revision=view.revision,
)
```

The same action name can appear in more than one instance. The session checks the actor's grant and the selected instance's current state.

## Expand a roster into child graphs

An `Expansion` creates one child graph for each entry in a declared roster input. Define the expansion on an automatic node. The runtime waits for the child graphs before advancing the parent. Roster values must be a tuple of distinct, nonempty string identifiers.

This supports workflows such as collecting details and approval for each insured person. Child instance paths include the parent and roster identifiers, for example `("policy", "insured", "Ana")`. Their actions target that full path.

## Storage and access

Use `ComposedSession.start_durable(ref, instance_id=..., registry=..., actor=..., store=...)` with an `ExecutionStore`. Save `session.id` and pass it to `ComposedSession.reopen(session_id, registry=..., store=...)` after a restart. Pass the registered graph object to `add_graph`. Keep every root graph version available in the registry. Expansion factories must reproduce the same child graph for a given member within that parent version.

The store commits the shared inputs, instance snapshots and events under one revision. Each instance uses the actor's field and action grants. The application decides who can access the composition and which graphs it can add.

For a working product-sharing and roster example, see [examples](./examples). The core [graph](./graphs) and [session](./sessions) concepts apply to each instance.
