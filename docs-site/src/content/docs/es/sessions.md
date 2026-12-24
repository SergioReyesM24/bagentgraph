---
title: Sesiones, actores y revisiones
description: Ejecuta grafos, aplica cambios con permisos y gestiona escrituras concurrentes.
group: concepts
order: 20
shortTitle: Sesiones
---

Una `Session` ejecuta un grafo sobre el estado mutable de un flujo de trabajo. Avanza por los nodos automáticos hasta que necesita datos, llega a una acción, completa el proceso o falla. La sesión guarda su revisión actual para que cada llamador modifique el estado que ha observado.

## Inicia y consulta

```python
session = await Session.start(
    graph,
    actor=actor,
    store=MemorySessionStore(),
)
view = await session.observe(actor=actor)
```

`observe` devuelve una `SessionView` con `id`, `revision`, `status`, el nodo actual, el motivo de espera, las acciones disponibles y los datos visibles para ese actor. El estado es `WAITING`, `COMPLETED` o `FAILED`. Una sesión en espera puede necesitar datos, una acción, reintento, revisión o grafos secundarios.

`MemorySessionStore` mantiene los datos en el proceso actual para desarrollo local y ejemplos. Para conservar ejecuciones independientes, utiliza un `ExecutionStore` como se explica en [persistencia](./persistence).

## Modifica las entradas

Al aportar datos, usa la revisión que recibiste en la vista:

```python
updated = await session.provide_data(
    actor=actor,
    values={AREA: 120},
    expected_revision=view.revision,
)
```

En un grafo semántico, cada valor debe referirse a un campo de entrada declarado. La sesión lo valida y comprueba que el actor tenga permisos de escritura. La vista filtra los datos con los permisos de lectura y solo muestra los campos que el actor puede editar. La aplicación construye el actor a partir de la identidad autenticada y la política vigente. `Actor` lleva esos permisos a la sesión.

Cuando cambian las entradas, el entorno utiliza las dependencias declaradas para invalidar los resultados y las decisiones afectadas y luego avanza el grafo con los datos nuevos. Puede reutilizar los resultados almacenados que no hayan cambiado. Un nodo afectado que ya se ejecutó y requiere revisión espera la acción reservada `review`. Concede esa acción solo a los actores que puedan revisar el trabajo.

## Ejecuta una acción disponible

Las acciones pertenecen a nodos y solo aparecen cuando el nodo espera una acción y el actor tiene el permiso correspondiente:

```python
confirmed = await session.perform_action(
    actor=actor,
    action="confirm_quote",
    expected_revision=updated.revision,
)
```

El entorno comprueba la disponibilidad y los permisos en cada llamada. Una revisión obsoleta genera `RevisionConflict` antes de comprobar la acción. Con una revisión actual, una acción no concedida o no disponible genera `ActionUnavailable`. Un manejador puede generar `RetryableNodeError` ante un error temporal, siempre que sea seguro repetirlo. La sesión espera entonces un reintento autorizado.

## Gestiona los conflictos de revisión

Cada modificación confirmada avanza la revisión. Si dos llamadores parten de la misma revisión, se confirma la primera escritura y la segunda recibe `RevisionConflict` con las revisiones esperada y actual. Por ejemplo, gestiona un conflicto volviendo a leer la sesión y reconsiderando la operación frente al estado nuevo.

```python
try:
    updated = await session.provide_data(
        actor=actor, values=changes, expected_revision=view.revision
    )
except RevisionConflict:
    view = await session.observe(actor=actor)
    # Reconcilia la intención con la vista actual antes de volver a escribir.
```

La comprobación de revisión evita que un estado antiguo sustituya a una confirmación reciente. El trabajo externo que realice un nodo queda fuera de esa transacción. Aplica idempotencia en la aplicación para esos efectos.

`session.events()` devuelve páginas de metadatos de eventos. `session.inspect()` devuelve la proyección estructural del grafo para inspeccionar la definición o su ejecución. Consulta la [referencia de la API](./api) para las firmas y [herramientas para agentes](./agent-tools) para exponer las operaciones de sesión sin depender de un proveedor concreto.
