---
title: Solución de problemas
shortTitle: Solución de problemas
description: Diagnostica problemas de instalación, permisos, revisiones, grafos y almacenamiento persistente.
group: reference
order: 20
---

Empieza por leer la vista actual de la sesión. Indica la revisión, el estado, el nodo, la causa de espera, las entradas pendientes, las acciones disponibles, los datos visibles y cualquier diagnóstico seguro:

```python
view = await session.observe(actor=actor)
print(view.status, view.waiting_for, view.missing_inputs, view.actions, view.diagnostic)
```

Interpreta `status` junto con `waiting_for`. `WAITING` describe varias esperas: datos, una acción, un reintento, una revisión o grafos hijos. `COMPLETED` indica que la ejecución del grafo ha terminado. `FAILED` incluye un diagnóstico cuando la ejecución se detiene por un error.

## Instalación e imports

| Síntoma | Causa probable | Qué comprobar |
|---|---|---|
| `ModuleNotFoundError: business_graph` | El paquete no está instalado en el entorno Python activo. | Instálalo desde la raíz con `python -m pip install -e .` y luego ejecuta el ejemplo con ese mismo Python. |
| `ModuleNotFoundError: fastapi`, `uvicorn` o `psycopg` | Falta una dependencia de integración opcional. | Instala `.[demo]` para la demo HTTP, `.[azure]` para el chat de Azure o `.[postgres]` para PostgreSQL. |
| Errores de sintaxis en `class C[T]` o `type Name = ...` | El proyecto requiere Python 3.12 o posterior. | Comprueba `python --version` y crea el entorno con Python 3.12 o superior. |
| El ejemplo no encuentra el paquete o sus archivos | Se ejecutó desde otro directorio. | Ejecuta los ejemplos del repositorio desde su raíz después de instalar el paquete. |

Usa `business_graph` para importar el núcleo e instala la distribución `bagentgraph`. El núcleo requiere Python 3.12 o posterior. FastAPI, React, las credenciales de Azure y PostgreSQL son integraciones opcionales.

## Datos pendientes o campos invisibles

Si `waiting_for` es `DATA`, revisa `missing_inputs`. Proporciona solo entradas declaradas. Los grafos con permisos aceptan referencias semánticas `FieldRef`. Cada referencia contiene `key`, `entity` y `scope`: cualquier cambio identifica otro campo.

En grafos semánticos, concede `write_fields` para las entradas que el actor deba editar y `read_fields` para los valores que deba recibir en `SessionView.data`. La capa de presentación usa los permisos de escritura para marcar las entradas declaradas como editables. Añade permisos de lectura para los resultados derivados que el actor deba ver. Construye `Actor` a partir de la identidad autenticada y la política de la aplicación.

Cuando el grafo espera una acción, envía una de las acciones anunciadas. Cuando espera grafos hijos (`CHILDREN`), opera sobre las instancias hijas indicadas para que el padre pueda continuar.

## `InvalidInput` al aportar datos

Comprueba estas causas frecuentes:

- La clave enviada debe coincidir con una entrada declarada del grafo.
- La referencia semántica tiene una clave, entidad o ámbito distintos.
- El valor no pasa el validador de `Field` o una regla de negocio de un nodo.
- Un grafo sencillo acepta solo los campos declarados por el nodo actual.

Los validadores comprueban y normalizan los datos antes de que la sesión los confirme. Un nodo semántico puede lanzar `InvalidInput` por una regla de negocio. Si se pueden corregir sus entradas declaradas, la vista vuelve a `WAITING` con `diagnostic == "invalid_business_input"`. Corrige la entrada indicada y envíala en la revisión actual. Un nodo con `business_validation_failed` necesita una definición de grafo o una ruta de entrada que ofrezca una entrada editable para el error.

## `ActionUnavailable` o ninguna acción disponible

Una acción está disponible solo si la sesión espera en su nodo y el actor tiene el permiso correspondiente. Consulta `actions` en la vista más reciente y comprueba el nombre de acción del nodo y `Actor.actions`. En una sesión compuesta, pasa también la ruta de la instancia que anunció la acción.

Con `ExecutionTools`, la aplicación también puede devolver este error si el grafo o la ejecución no existe o si el actor carece de acceso. Vuelve a comprobar los permisos de la aplicación y la política de `ExecutionAccess`. La respuesta presenta igual los destinos ausentes y los inaccesibles para proteger la existencia de las ejecuciones restringidas.

## `RevisionConflict` tras una escritura

Cada escritura correcta avanza la revisión. Otro proceso puede confirmar un cambio entre tu lectura y escritura, por lo que una solicitud con `expected_revision` antiguo produce `RevisionConflict` con los valores `expected` y `actual`.

Vuelve a leer o descubrir la ejecución, muestra los datos actuales si hace falta y evalúa de nuevo el cambio deseado con la revisión nueva antes de enviarlo. El estado más reciente puede haber cambiado el significado de la escritura anterior. La API de presentación devuelve HTTP 409 con la vista actual en este caso.

## Una sesión está en estado `FAILED`

Usa el diagnóstico de la vista para identificar el tipo de problema. Entre los valores frecuentes están: `node_execution_failed` (un nodo lanzó una excepción inesperada), `invalid_node_result_or_guard` (falló un resultado o una guarda de transición), `no_eligible_transition`, `ambiguous_transition`, `business_validation_failed` y `automatic_step_limit`.

La vista de sesión proporciona un diagnóstico seguro para los fallos de nodos. Usa los registros de la aplicación y la observabilidad del nodo para consultar las excepciones internas y sus tracebacks. Corrige el grafo o la dependencia externa y gestiona la ejecución fallida según la política de la aplicación. Una sesión fallida permanece en ese estado hasta que la aplicación inicia otra.

Para un fallo transitorio conocido, lanza `RetryableNodeError` cuando sea seguro ejecutar el nodo otra vez. La sesión esperará a la acción reservada `retry`. Concede `retry` y cualquier permiso de acción que requiera ese nodo al actor autorizado a solicitarlo. Reserva los reintentos para operaciones idempotentes o nodos cuyos efectos externos se puedan repetir sin riesgo.

## PostgreSQL y reinicios de procesos

- Instala `.[postgres]` y abre el pool con `async with PostgresExecutionStore(dsn) as store` para que se inicie y cierre con la aplicación.
- Aplica el esquema de forma explícita durante el despliegue con `await store.migrate()` antes de atender solicitudes.
- Al reabrir, registra la entrada de `GraphRef` con la misma clave y versión guardadas. No se sustituye una versión ausente de forma automática.
- Mantén un pool por proceso. Usa una base de datos compartida cuando las réplicas deban reabrir las mismas ejecuciones.
- En Windows, inicia el pool asíncrono de Psycopg con `asyncio.SelectorEventLoop`, mediante `asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`.

`MemorySessionStore` es local a un bucle de eventos y pierde los datos cuando termina el proceso. La persistencia PostgreSQL de esta versión admite ejecuciones independientes de `Session`. `ComposedSession` usa almacenamiento en memoria. Si se pierde la conexión durante una confirmación, el cliente puede no saber si la escritura terminó. Vuelve a leer la ejecución antes de decidir y aplica idempotencia en la aplicación a los efectos externos.

Para configurar Azure, el frontend y las rutas de inspección de la demo, consulta [Presentación](./presentation). Para la API y las excepciones públicas, consulta la [referencia de API](./api).
