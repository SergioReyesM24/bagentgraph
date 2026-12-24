---
title: Build a user interface
description: Turn an authorized session view into a stable JSON projection for forms and clients.
group: guides
order: 30
shortTitle: Presentation
---

The core separates workflow execution from presentation. Call `session.observe(actor=actor)` to get a permission-filtered view, then use `Presentation` and `present` to produce a JSON-friendly projection for a form, API, or other client.

## Describe fields and actions

Map field keys to labels, groups, and display types. Use the same configuration to name action buttons and graph instances:

```python
from business_graph.presentation import FieldPresentation, Presentation, present

presentation = Presentation(
    groups={"property": "Property", "quote": "Quote"},
    fields={
        "property.area_m2": FieldPresentation("Area", "property", "number"),
        "policy.premium_eur": FieldPresentation("Premium", "quote", "number"),
    },
    actions={"confirm_quote": "Confirm quote"},
)

view = await session.observe(actor=actor)
document = present(view, presentation)
```

The result includes a schema version, session revision and status, field groups, available actions, instances, and issues. Shared fields have one entry. Instance outputs and actions retain their instance paths. An omitted `value` means the field has not been supplied. An explicit JSON `null` is a value.

`present` formats an authorized view. The application authenticates callers and checks ownership before returning the view. Use the actor-bound view for an API response and avoid serializing internal session state directly.

## Connect a browser client

The repository's optional FastAPI and React demo illustrates one HTTP adapter over a composed insurance session. Install its optional server extra from the repository root and start the local API:

```sh
python -m pip install -e ".[demo]"
python -m uvicorn examples.presentation.app:app --host 127.0.0.1 --port 8765
```

In another terminal, install the demo's frontend dependencies and start Vite:

```sh
npm --prefix examples/presentation/frontend ci
npm --prefix examples/presentation/frontend run dev -- --port 4173 --strictPort
```

Open `http://127.0.0.1:4173`. The demo routes (`/api/sessions/...`) and JSON request shapes show one possible HTTP adapter. The package leaves HTTP protocol design to each application. The demo uses fictional identities and data. Production applications supply their own authentication, ownership policy, and diagnostics access.

The demo can optionally add a shared chat interface and local graph inspector. See [examples](./examples) for configuration. Read [sessions](./sessions) for the actor grants and revisions behind the JSON view.
