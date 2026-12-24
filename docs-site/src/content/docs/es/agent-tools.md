---
title: Conecta un agente de IA
description: Expón ejecuciones de grafo autorizadas mediante herramientas asíncronas independientes del proveedor.
group: guides
order: 10
shortTitle: Herramientas para agentes
---

`AgentToolSet` configura juntas las herramientas `discover`, `provide_data` y `perform_action`. La aplicación fija el `Actor` autenticado y establece la conexión con el proveedor de modelos.

Esta guía corresponde a la rama de desarrollo `main`. Para el paquete publicado, consulta la [guía de integración de la v0.2.0](https://github.com/SergioReyesM24/bagentgraph/blob/v0.2.0/README.md#let-an-agent-operate-independent-executions).

## Configura las tres herramientas

| Modo | Constructor | `execution_id` |
| --- | --- | --- |
| La aplicación fija la sesión | `AgentToolSet.for_session(session, actor=actor, presentation=presentation)` | El esquema lo omite. El despacho rechaza una llamada que lo incluya. |
| El agente elige la ejecución | `AgentToolSet.for_executions(access, actor=actor)` | Obligatorio en las tres llamadas. Se comprueba el acceso al destino de cada llamada. |

Registra `definitions()` con el formato de funciones del proveedor. Cuando llegue una llamada, pasa el nombre de la función y el objeto JSON decodificado a `invoke()`.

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

Una acción recibe `name` y `expectedRevision`. En una sesión compuesta fijada recibe también la ruta `instanceId` que aparece en el catálogo. En una sesión independiente, la acción opera sobre la instancia raíz. Las APIs Python `AgentTools` y `ExecutionTools` permanecen disponibles. Registra `list_targets()` y `start(graph_id)` de `ExecutionTools` por separado si la aplicación permite buscar o iniciar ejecuciones.

## Vincula la política de la aplicación

Implementa las tres operaciones de `ExecutionAccess` que controla la aplicación:

- `catalog(actor=...)` enumera los grafos que puede iniciar el actor y las ejecuciones a las que tiene acceso.
- `start(graph_id, actor=...)` comprueba los permisos sobre el grafo e inicia una sesión, o devuelve `None` si el grafo no está disponible.
- `resolve(execution_id, actor=...)` vuelve a comprobar el acceso en cada llamada y devuelve una ejecución, o `None` si no existe o no es accesible.

Resuelve la identidad autenticada del usuario antes de crear un `Actor`. Configura sus permisos de acción, lectura de campos y escritura de campos según la política actual de la aplicación. Mantén las comprobaciones de titularidad en `ExecutionAccess`, donde cada identificador de sesión se autoriza según la política vigente.

Envuelve la sesión autorizada y su configuración de presentación en `Execution` y crea la interfaz:

```python
from business_graph import FieldRef
from business_graph.agent_tools import ExecutionTools

AMOUNT = FieldRef("amount", "request", "input")

# `access` implementa ExecutionAccess y `actor` procede de la autenticación.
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

`ExecutionAccess.start` crea la sesión y devuelve `Execution(session, Presentation(...))`. El adaptador específico del proveedor transforma estos métodos asíncronos en llamadas de herramientas o funciones. Convierte las identidades de campo recibidas en JSON a valores `FieldRef` antes de llamar a `provide_data`.

## Expón las operaciones

| Método | Uso |
| --- | --- |
| `list_targets()` | Enumera los grafos que se pueden iniciar y las ejecuciones accesibles. |
| `start(graph_id)` | Inicia un grafo autorizado y devuelve su catálogo actual. |
| `discover(execution_id)` | Devuelve el estado, la revisión, los campos editables, las acciones y los avisos. |
| `provide_data(execution_id, changes, expected_revision=...)` | Envía referencias semánticas de campo con sus valores. |
| `perform_action(execution_id, name, expected_revision=...)` | Solicita una acción disponible para el actor en ese momento. |

El catálogo devuelto incluye los campos que el actor puede editar. La sesión también filtra las vistas observadas según sus permisos de lectura. Las acciones solo aparecen cuando el actor puede usarlas en el estado actual. El entorno valida los valores y comprueba de nuevo los permisos al aplicar la operación.

## Gestiona llamadas obsoletas

Cada escritura requiere la revisión devuelta por `start` o `discover`. Si se genera `RevisionConflict`, consulta `discover` y reconsidera el cambio solicitado con la revisión nueva. Reconcilia la intención de la persona o del agente con el estado actual antes de volver a enviar un cambio o una acción.

Incluye las reglas para el agente en su prompt o en la política de la aplicación. El agente puede reutilizar una ejecución cuando la persona se refiera a ella e iniciar otra según las reglas del producto. Aplica las restricciones de inicio en `ExecutionAccess.catalog` y `ExecutionAccess.start`.

Consulta [ejemplos](./examples) para ver un agente determinista que usa dos ejecuciones independientes y [sesiones](./sessions) para conocer las revisiones y los permisos subyacentes.
