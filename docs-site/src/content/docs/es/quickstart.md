---
title: Guía rápida
description: Instala Business Agent Graph y ejecuta tu primer flujo con permisos por actor.
group: start
order: 20
shortTitle: Guía rápida
---

En esta guía crearás un flujo pequeño que recibe el nombre de una persona y genera un saludo. Usarás referencias semánticas de campo, validación y un actor con permisos explícitos de lectura y escritura.

## Instalación

Necesitas Python 3.12 o posterior. Clona el repositorio e instala el paquete en modo editable:

```sh
git clone https://github.com/SergioReyesM24/bagentgraph.git
cd bagentgraph
python -m pip install -e .
```

## Define el grafo

Guarda este código como `quickstart.py` en la raíz del repositorio:

```python
import asyncio

from business_graph import (
    Actor, Field, FieldRef, Graph, MemorySessionStore, Node, NodeContext,
    NodeResult, Session,
)

NAME = FieldRef("person.name", "applicant", "application")
GREETING = FieldRef("person.greeting", "applicant", "result")


def require_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Escribe un nombre que no esté vacío")
    return value.strip()


async def greet(context: NodeContext) -> NodeResult:
    return NodeResult({GREETING: f"¡Hola, {context.inputs[NAME]}!"})


async def main() -> None:
    graph = Graph(
        initial="greet",
        fields=(Field(NAME.key, require_name), Field(GREETING.key, str)),
        input_fields=(NAME,),
        nodes=(
            Node(
                "greet", greet, inputs=(NAME,), outputs=(GREETING,),
                safe_to_recompute=True,
            ),
        ),
    )
    actor = Actor(
        "reader",
        read_fields={NAME, GREETING},
        write_fields={NAME},
    )
    session = await Session.start(
        graph, actor=actor, store=MemorySessionStore()
    )

    view = await session.observe(actor=actor)
    result = await session.provide_data(
        actor=actor,
        values={NAME: "Ana"},
        expected_revision=view.revision,
    )
    print(result.data[GREETING])


asyncio.run(main())
```

Ejecútalo con:

```sh
python quickstart.py
```

El resultado es `¡Hola, Ana!`. Al iniciarse, la sesión espera a que se proporcione `NAME`. Al recibirlo, valida el valor, ejecuta `greet` y avanza la revisión de la sesión. Este nodo solo crea una cadena, por lo que se puede recalcular de forma segura. Marca así un nodo únicamente cuando repetir su trabajo sea seguro.

## Qué declara el código

- `FieldRef` identifica un campo mediante su clave, entidad y ámbito. Una misma clave puede identificar campos distintos si cambian la entidad o el ámbito.
- `Field` normaliza o rechaza los valores antes de que entren en el flujo.
- `Node` declara sus entradas y salidas. El manejador recibe solo la proyección de entradas declaradas.
- `Actor` concede acceso a campos concretos. El entorno filtra los datos devueltos y comprueba estos permisos antes de aceptar escrituras.
- `expected_revision` condiciona la escritura al estado que observó quien la solicita. Si otra escritura avanzó la sesión, el entorno genera `RevisionConflict`.

El ejemplo usa una sesión en memoria, por lo que sus datos solo duran lo que exista ese almacén. Continúa con [grafos](./graphs) y [sesiones](./sessions) para conocer el modelo de ejecución. Para integrar un formulario HTTP, un agente o un almacén duradero, consulta las guías de [presentación](./presentation), [herramientas para agentes](./agent-tools) y [persistencia](./persistence).
