---
title: Referencia de la API
description: Consulta los tipos públicos de Python, las operaciones de sesión y los módulos de integración opcionales.
group: reference
order: 10
shortTitle: Referencia de la API
---

La distribución se llama `bagentgraph`. Importa la API principal desde `business_graph`. El núcleo requiere Python 3.12 o posterior. Los frameworks web, las bases de datos y las integraciones con proveedores de modelos son opcionales.

## Exportaciones principales

El paquete raíz exporta estos tipos y errores:

| Área | Nombres públicos |
| --- | --- |
| Definición de grafos | `Graph`, `GraphBuilder`, `Node`, `NodeContext`, `NodeResult`, `Transition`, `Expansion` |
| Campos | `Field`, `FieldRef`, `InvalidInput` |
| Actores y sesiones | `Actor`, `Session`, `SessionView`, `MemorySessionStore`, `RevisionConflict`, `ActionUnavailable` |
| Composición | `ComposedSession`, `ComposedView`, `InstanceId` |
| Estado de ejecución | `Status`, `WaitReason`, `RetryableNodeError` |

## Operaciones habituales

| Tipo | Operación | Descripción |
| --- | --- | --- |
| `Session` | `start(graph, *, actor, store)` | Crea una sesión independiente y avanza el trabajo automático. |
| `Session` | `observe(*, actor)` | Lee una `SessionView` filtrada por permisos. |
| `Session` | `provide_data(*, actor, values, expected_revision)` | Valida y aplica valores de entrada declarados. |
| `Session` | `perform_action(*, actor, action, expected_revision)` | Ejecuta una acción disponible en el estado actual. |
| `Session` | `events(*, after=None, through=None, limit=50)` | Lee una página de metadatos de eventos. |
| `Session` | `inspect(*, definition=False)` | Inspecciona el estado de ejecución o la definición estática. |
| `ComposedSession` | `start(graph, *, instance_id, actor, store)` | Inicia una composición con una instancia raíz. |
| `ComposedSession` | `add_graph(graph, *, instance_id, actor, expected_revision)` | Añade una instancia de grafo independiente. |
| `ComposedSession` | `perform_action(*, instance_id, actor, action, expected_revision)` | Ejecuta una acción en la ruta de instancia elegida. |

Cada escritura de sesión necesita `expected_revision`. `RevisionConflict` indica que el estado cambió desde que el llamador lo observó. `InvalidInput` señala un valor o referencia no válidos. `ActionUnavailable` indica que el actor no puede realizar la edición o acción en el estado actual.

## Módulos opcionales

| Módulo | API pública | Uso |
| --- | --- | --- |
| `business_graph.agent_tools` | `AgentToolSet`, `ExecutionAccess`, `Execution`, `ExecutionTools`, `AgentTools` | Configura esquemas y despacho para una sesión fijada o ejecuciones elegidas por el agente. |
| `business_graph.persistence` | `ExecutionStore`, `ExecutionRecord`, `EventRecord`, `EventCursor`, `GraphRef`, `GraphVersionUnavailable` | Implementa almacenamiento duradero y registro de versiones de grafo. |
| `business_graph.postgres` | `PostgresExecutionStore` | Almacén opcional de ejecuciones y eventos en PostgreSQL. Instálalo con `bagentgraph[postgres]`. |
| `business_graph.presentation` | `Presentation`, `FieldPresentation`, `present` | Da formato de documento JSON a una vista autorizada. |
| `business_graph.inspection` | `describe_graph`, `inspect_session`, `to_mermaid` | Proyecta la estructura del grafo y representa la proyección como Mermaid. |

Algunas API de integración opcionales se encuentran en módulos junto a las exportaciones principales de `business_graph`. Consulta las guías de [herramientas para agentes](./agent-tools), [persistencia](./persistence) y [presentación](./presentation) para conocer sus contratos de adaptador. Las anotaciones de tipo y el código fuente son la referencia para las firmas actuales.
