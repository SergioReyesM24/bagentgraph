# Changelog

## 0.4.0

- Configure `AgentToolSet` for a fixed execution or for multiple executions selected by ID.
- Browse the graph catalog and inspect historical execution topology using versioned graph definitions stored in PostgreSQL.
- Run the read-only PostgreSQL viewer locally with `bagentgraph[viewer]` and `bagentgraph ui`. The wheel includes the viewer frontend, and the reference lab uses the same viewer API.
- Configure shared viewer identities and ownership to restrict access to executions and field values. Optionally display tool attempts persisted separately from committed execution events.
- Read the project documentation in English and Spanish.

## 0.2.0

- Operate multiple independent graph executions from the same agent using `ExecutionTools`. Each execution has its own data, available actions, and revision.
- Persist execution snapshots and events through the asynchronous `ExecutionStore` contract. The optional PostgreSQL adapter includes a bounded pool and explicit migrations.
- Resume an execution on another replica using its ID and exact graph version. Conditional writes detect revision conflicts.
- Inspect authorized executions in the opt-in read-only viewer. Activity distinguishes tool attempts, conflicts, and committed changes. Graph and Data show the execution's state and permitted values.
- Try the two-pod reference lab with PostgreSQL and Chromium. The Python core still supports in-memory use.

## 0.1.0

- Asynchronous execution of business graphs with explicit actions and revision checks.
- Scoped semantic fields and selective recalculation.
- Composed sessions and expansion by stable entity identity.
- A reference HTTP and React demo with a shared form and chat.
- Provider-independent agent tools and optional Azure OpenAI integration.
- JSON and Mermaid inspection with event history grouped by revision.
