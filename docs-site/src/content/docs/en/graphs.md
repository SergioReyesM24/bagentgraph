---
title: Graphs and nodes
description: Define a workflow with semantic fields, asynchronous node handlers, and explicit transitions.
group: concepts
order: 10
shortTitle: Graphs
---

A `Graph` describes a workflow. It names an initial node, defines the nodes and their transitions, and can declare the fields used to pass data between them. Each `Session` runs the graph definition against its own state.

## Define fields

For permission-aware workflows, declare `Field` definitions and use `FieldRef` values for inputs and outputs:

```python
from business_graph import Field, FieldRef, Graph, Node, NodeResult, Transition

AREA = FieldRef("property.area_m2", "property-1", "application")
PREMIUM = FieldRef("policy.premium_eur", "policy-1", "quote")

def positive_integer(value):
    if type(value) is not int or value <= 0:
        raise ValueError("Expected a positive whole number")
    return value


fields = (Field(AREA.key, positive_integer), Field(PREMIUM.key, positive_integer))
```

A reference identifies a field by `key`, `entity`, and `scope`. The definition's normalizer validates or transforms values. It should reject values outside the business rule before accepting them.

Every semantic input must appear in `input_fields`. Every other field a node or transition reads must be declared as a node output. The graph checks references and output declarations when it is built.

## Add node handlers

A node is an asynchronous handler with declared inputs, optional outputs, and an optional action name:

```python
async def calculate(context):
    area = context.inputs[AREA]
    return NodeResult({PREMIUM: area * 2})

quote = Node(
    "quote",
    calculate,
    inputs=(AREA,),
    outputs=(PREMIUM,),
    safe_to_recompute=True,
)
```

The handler receives a `NodeContext` with its `inputs`, the session and node identifiers, the current actor identifier, and an instance path when the graph is composed. It should use only the values it declares. For semantic graphs, returned output keys must exactly match `outputs` and their values pass through the corresponding `Field` validators.

Set `safe_to_recompute=True` only when repeating a previously completed handler is safe. This is useful for deterministic calculations. After input changes, previously run nodes without that guarantee pause for review. Give external effects their own application-level idempotency strategy when callers may retry them.

## Connect nodes

Transitions describe possible next nodes. A graph with semantic fields should declare the fields each guard reads:

```python
async def location(context):
    return NodeResult()

async def quote(context):
    return NodeResult({PREMIUM: context.inputs[AREA] * 2})

graph = Graph(
    initial="location",
    fields=fields,
    input_fields=(AREA,),
    nodes=(
        Node("location", location, inputs=(AREA,), safe_to_recompute=True),
        Node("quote", quote, inputs=(AREA,), outputs=(PREMIUM,), safe_to_recompute=True),
    ),
    transitions=(Transition("location", "quote"),),
)
```

When a node has multiple outgoing transitions, exactly one guard must be eligible for the current data. Use an unguarded transition only as the node's sole outgoing route. A terminal node completes the graph. Invalid or ambiguous routing fails the session with a diagnostic.

For a human or agent step, set `action="confirm_quote"` on the node. The session pauses at that node and exposes the action only to actors granted that action. Actions are checked against the live session state when requested.

## Choose a graph style

Graphs without semantic `Field` definitions can use string keys and validate data in their handlers. Semantic fields add centralized normalization, field-level permissions, dependency tracking, and safer invalidation. Use semantic fields for new workflows that need actor-specific data access. The string-key form remains useful for small workflows without those rules.

`GraphBuilder` offers a decorator-based way to register nodes and transitions. It builds the same `Graph` model and is optional. Use `Graph` directly when explicit, local declarations are easier to follow.

Next, see how a graph runs in a [session](./sessions), or how several graphs share inputs in [composition](./composition).
