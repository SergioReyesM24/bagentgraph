---
title: Persistencia de ejecuciones
description: Almacena ejecuciones independientes con concurrencia optimista y definiciones de grafo versionadas.
group: guides
order: 20
shortTitle: Persistencia
---

El núcleo define el contrato `ExecutionStore` para persistir ejecuciones independientes de grafos. El almacén conserva una instantánea JSON y los eventos confirmados con cada revisión. Las escrituras requieren la revisión esperada para evitar que procesos concurrentes sustituyan el estado sin avisar.

## Asocia cada ejecución a una versión de grafo

Registra las definiciones bajo un `GraphRef` estable con clave y versión. Al iniciar una sesión duradera se guarda esa referencia. Al reabrir, se resuelve la misma versión del registro de la aplicación y se restaura la instantánea sin volver a ejecutar los nodos. Sigue este patrón para iniciar y reabrir una sesión.

```python
from business_graph import Session
from business_graph.persistence import GraphRef

ref = GraphRef("quote", "1")
registry = {ref: graph}

session = await Session.start_durable(
    ref, registry=registry, actor=actor, store=store
)
resumed = await Session.reopen(
    session.id, registry=registry, store=store
)
```

Mantén registradas las versiones antiguas mientras haya ejecuciones que las utilicen. La reapertura requiere que la versión almacenada esté en el registro y genera `GraphVersionUnavailable` si falta. Conserva fijas la versión del grafo y la del formato durante cada ejecución.

## Implementa el contrato del almacén

Implementa los métodos asíncronos `create`, `read`, `commit` y `read_events` de `ExecutionStore`. La creación empieza en la revisión cero. Una confirmación comprueba `expected_revision`, avanza exactamente una revisión y publica la instantánea y sus eventos de forma atómica. Una escritura obsoleta genera `RevisionConflict`. Las páginas de eventos se ordenan por revisión y posición y pueden leerse hasta una revisión coherente.

Mantén la comprobación de compare-and-swap y la escritura de la instantánea y los eventos en la misma transacción. Si se pierde la conexión durante una confirmación y no se sabe si se completó, vuelve a leer la ejecución antes de decidir si reintentas. Los manejadores pueden realizar efectos externos más de una vez, así que aplica idempotencia a nivel de aplicación.

## Usa el adaptador opcional para PostgreSQL

Instala la dependencia opcional y aplica la migración como parte del despliegue antes de atender solicitudes. Usa el extra del paquete que aparece aquí.

```sh
python -m pip install -e ".[postgres]"
```

Abre un pool asíncrono acotado de `PostgresExecutionStore` por proceso y ciérralo al apagarlo. Registra las mismas versiones de grafo en cada réplica. Registra y verifica en la aplicación quién es titular de cada ejecución. Consulta [ejemplos de PostgreSQL](./examples) para ver el adaptador de referencia y el laboratorio de dos pods.

En esta versión, la persistencia admite sesiones `Session` independientes. `ComposedSession` permanece en memoria. Para ejemplos locales sin reinicios, `MemorySessionStore` no necesita una base de datos. Consulta la [referencia](./api) para más detalles de los tipos.
