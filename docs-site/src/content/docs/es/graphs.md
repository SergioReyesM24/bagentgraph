---
title: Grafos y nodos
description: Define flujos con campos semánticos, manejadores asíncronos y transiciones explícitas.
group: concepts
order: 10
shortTitle: Grafos
---

Un `Graph` describe un flujo de trabajo. Indica el nodo inicial, define los nodos y sus transiciones y puede declarar los campos que transportan datos entre ellos. Cada `Session` ejecuta la definición sobre su propio estado.

## Define los campos

Para obtener permisos por campo, declara definiciones `Field` y usa valores `FieldRef` para las entradas y salidas:

```python
from business_graph import Field, FieldRef, Graph, Node, NodeResult, Transition

AREA = FieldRef("property.area_m2", "property-1", "application")
PREMIUM = FieldRef("policy.premium_eur", "policy-1", "quote")

def positive_integer(value):
    if type(value) is not int or value <= 0:
        raise ValueError("Se esperaba un número entero positivo")
    return value


fields = (Field(AREA.key, positive_integer), Field(PREMIUM.key, positive_integer))
```

Una referencia identifica un campo mediante `key`, `entity` y `scope`. La definición normaliza o valida el valor. El normalizador debe rechazar los valores que incumplan las reglas de negocio antes de aceptarlos.

Cada entrada semántica debe aparecer en `input_fields`. Los demás campos que lea un nodo o una transición deben estar declarados como salida de algún nodo. El grafo comprueba las referencias y las salidas al construirse.

## Añade manejadores de nodo

Un nodo es un manejador asíncrono con entradas declaradas, salidas opcionales y un nombre de acción opcional:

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

El manejador recibe un `NodeContext` con sus `inputs`, los identificadores de sesión y nodo, el identificador del actor actual y, en un grafo compuesto, la ruta de la instancia. Debe utilizar solo los valores que declara. En los grafos semánticos, las claves devueltas deben coincidir exactamente con `outputs` y sus valores pasan por los validadores `Field` correspondientes.

Usa `safe_to_recompute=True` solo si es seguro volver a ejecutar un manejador completado. Es adecuado para cálculos deterministas. Tras un cambio de entrada, los nodos ejecutados sin esa garantía esperan una revisión. Asigna a los efectos externos una estrategia de idempotencia propia de la aplicación cuando los llamadores puedan repetirlos.

## Conecta los nodos

Las transiciones indican cuáles pueden ser los nodos siguientes. En grafos semánticos, declara los campos que lee cada condición:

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

Si un nodo tiene varias transiciones salientes, exactamente una de sus condiciones debe cumplirse con los datos actuales. Usa una transición sin condición solo como única ruta saliente del nodo. Un nodo terminal completa el grafo. Las rutas no válidas o ambiguas dejan la sesión fallida con un diagnóstico.

Para añadir una etapa humana o de agente, asigna `action="confirm_quote"` al nodo. La sesión se detiene en ese nodo y solo muestra la acción a los actores que la tienen concedida. La acción se comprueba frente al estado actual al solicitarla.

## Elige el estilo de grafo

Los grafos sin definiciones semánticas `Field` pueden usar claves de texto y validar los datos en los manejadores. Los campos semánticos añaden normalización centralizada, permisos por campo, seguimiento de dependencias e invalidación más segura. Usa campos semánticos en los flujos nuevos que necesiten controlar el acceso a los datos por actor. El formato con claves de texto sigue siendo útil para flujos pequeños sin esas reglas.

`GraphBuilder` ofrece una alternativa basada en decoradores para registrar nodos y transiciones. Construye el mismo modelo `Graph` y es opcional. Usa `Graph` directamente si las declaraciones explícitas y locales son más fáciles de seguir.

Continúa con [sesiones](./sessions) para ver cómo se ejecuta un grafo o con [composición](./composition) para combinar varios y compartir entradas.
