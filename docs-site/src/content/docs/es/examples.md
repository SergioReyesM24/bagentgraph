---
title: Ejemplos prácticos
shortTitle: Ejemplos
description: Crea y ejecuta flujos, combina sesiones, conecta un agente y persiste ejecuciones independientes.
group: guides
order: 40
---

Esta guía pasa de un grafo pequeño a los ejemplos ejecutables de seguros, agentes y PostgreSQL del repositorio. Instala el paquete desde la raíz del repositorio antes de ejecutarlos:

```sh
python -m pip install -e .
python examples/home_insurance.py
python examples/combined_insurance.py
python -m examples.agent_executions
```

Los ejemplos usan datos ficticios. El núcleo de Python requiere Python 3.12 o posterior. Los frameworks web y los servicios en la nube se añaden como integraciones opcionales.

## Empieza con un grafo

Un grafo declara su nodo inicial y los campos que lee cada nodo. Un nodo devuelve sus resultados. La sesión ejecuta los nodos automáticos y se detiene cuando necesita datos o una acción autorizada.

```python
import asyncio

from business_graph import Actor, Graph, MemorySessionStore, Node, NodeResult, Session


async def greet(context):
    return NodeResult({"greeting": f"Hello, {context.inputs['name']}"})


async def main():
    graph = Graph(
        initial="greet",
        nodes=(Node("greet", greet, ("name",)),),
    )
    actor = Actor("reader")
    session = await Session.start(graph, actor=actor, store=MemorySessionStore())
    initial = await session.observe(actor=actor)
    completed = await session.provide_data(
        actor=actor,
        values={"name": "Ana"},
        expected_revision=initial.revision,
    )
    print(completed.data["greeting"])


asyncio.run(main())
```

`Session.start` devuelve un objeto `Session`. Llama a `observe` para leer la vista actual y pasa su `revision` a cada escritura. El ejemplo usa claves de campo de tipo cadena para un grafo pequeño. Los grafos con permisos usan referencias semánticas `FieldRef` y declaran validadores. Consulta [Grafos](./graphs) para definirlos y [Sesiones](./sessions) para conocer las revisiones y permisos de los actores.

## Valida los datos y declara las acciones

El [ejemplo completo de seguro de hogar](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/home_insurance.py) muestra un grafo sencillo con claves de cadena y otro con campos semánticos. Valida la superficie de la vivienda, calcula una cotización y espera a `confirm_quote`. El cliente aporta los datos. Un actor distinto con el permiso de esa acción confirma la cotización.

En un grafo semántico, `FieldRef` identifica un campo mediante su clave, entidad y ámbito. Usa la misma referencia donde se comparta exactamente ese campo. `Field` contiene su validador, e `input_fields` indica qué referencias puede proporcionar quien llama. Concede a cada actor solo los permisos que la aplicación haya confirmado:

```python
from business_graph import Actor, FieldRef

AREA = FieldRef("property.area_m2", "property-1", "application")
PREMIUM = FieldRef("policy.premium_eur", "policy-1", "quote")

customer = Actor(
    "customer",
    read_fields={PREMIUM},
    write_fields={AREA},
)
```

Si una entrada puede cambiar un resultado, marca el nodo con `safe_to_recompute=True` cuando sea seguro ejecutarlo otra vez. Asigna su propia estrategia de idempotencia a los nodos con efectos externos. Consulta [Composición](./composition) para compartir datos entre grafos.

## Combina flujos relacionados

Usa `ComposedSession` cuando varios productos deban compartir campos semánticos y conservar su propio progreso y acciones. Inicia el primer grafo y añade otro con `add_graph`. Un `FieldRef` compartido identifica un dato de sesión. Cada instancia del grafo conserva su ruta y estado.

El [ejemplo de seguros combinados](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/combined_insurance.py) muestra dos patrones:

- Los productos de hogar y vida comparten la fecha de nacimiento, pero mantienen separadas sus cotizaciones y confirmaciones.
- Una lista de asegurados se expande a un grafo hijo por persona. Al quitar a alguien de la lista, se elimina su instancia hija activa.

La composición usa sesiones en memoria. Para ejecuciones independientes respaldadas por PostgreSQL, usa `Session`. Consulta [Persistencia](./persistence).

## Conecta un agente a las ejecuciones

`ExecutionTools` ofrece al adaptador del agente operaciones independientes del proveedor: `list_targets`, `start`, `discover`, `provide_data` y `perform_action`. La aplicación implementa `ExecutionAccess` para comprobar los permisos sobre grafos y ejecuciones en cada llamada y después enlaza un `Actor` autenticado con las herramientas. Obtén la identidad y los permisos del actor mediante la autenticación y la política de la aplicación.

El [ejemplo de ejecuciones de agente](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/agent_executions.py) usa un agente determinista con dos flujos independientes. Su adaptador JSON convierte cada objeto `{key, entity, scope}` en `FieldRef` antes de llamar a `provide_data`. Ante un `RevisionConflict`, vuelve a descubrir la ejecución y decide si el cambio deseado sigue teniendo sentido en la revisión nueva. El ejemplo deja la confirmación de la cotización a una persona.

Para usar PostgreSQL compartido y comprobar la propiedad de las ejecuciones, consulta [el ejemplo de agente persistente](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/durable_agent_postgres.py). Para conocer las firmas y los límites de autorización, consulta [Herramientas de agente](./agent-tools).

## Persiste ejecuciones independientes

Instala la dependencia opcional y crea un pool acotado por proceso de la aplicación:

```sh
python -m pip install -e ".[postgres]"
```

Ejecuta `await store.migrate()` como paso explícito de despliegue antes de atender solicitudes. Registra cada grafo con una clave y versión estables de `GraphRef`. `Session.start_durable` fija esa referencia. `Session.reopen` restaura la instantánea guardada con la versión correspondiente del registro y devuelve una sesión en ese estado. Cierra el pool al detener la aplicación. La [guía de PostgreSQL](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/durable_postgres/README.md) explica las migraciones y la propiedad. El [laboratorio de dos pods](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/durable_pods/README.md) prueba la recuperación entre pods.

En Windows, ejecuta la aplicación que abre el pool asíncrono de Psycopg con `asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)`. Usa idempotencia a nivel de aplicación para los efectos externos de los nodos cuando el cliente pueda reintentar tras un fallo de conexión.

## Ejecuta la demo web

La presentación es un adaptador local opcional. Instala las dependencias con `python -m pip install -e ".[demo]"`, inicia `examples.presentation.app` con Uvicorn y después instala y ejecuta el frontend desde `examples/presentation/frontend`. La [guía de presentación](./presentation) y el [README de la demo](https://github.com/SergioReyesM24/bagentgraph/blob/main/examples/presentation/README.md) incluyen los comandos para Windows, la configuración opcional de Azure OpenAI y el inspector local.
