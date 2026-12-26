---
title: Composición de instancias de grafo
description: Combina flujos independientes, comparte entradas semánticas y crea grafos secundarios a partir de una lista.
group: concepts
order: 30
shortTitle: Composición
---

Utiliza `ComposedSession` cuando un proceso de negocio incluya varias instancias de grafo que deban compartir entradas y mantener su propio progreso y sus propias acciones. La composición tiene una única revisión de sesión y una vista para cada instancia.

## Comparte una entrada entre productos

Cada grafo declara sus entradas y salidas. Si dos grafos usan el mismo `FieldRef`, la composición almacena esa entrada una vez y la proporciona a ambos. Reutiliza el mismo objeto `Field` en los grafos que compartan una referencia.

Inicia la primera instancia y añade otra con un identificador distinto:

```python
session = await ComposedSession.start(
    home_graph,
    instance_id="home",
    actor=actor,
    store=MemorySessionStore(),
)
view = await session.add_graph(
    life_graph,
    instance_id="life",
    actor=actor,
    expected_revision=0,
)
```

Las entradas compartidas usan la operación habitual de sesión:

```python
view = await session.provide_data(
    actor=actor,
    values={BIRTH_DATE: "1985-05-01"},
    expected_revision=view.revision,
)
```

La composición valida cada campo una vez y comprueba los permisos de escritura del actor. Después, avanza todas las instancias afectadas. Cada instancia conserva sus propios resultados, estado y acciones disponibles, mientras que las modificaciones comparten la revisión de la composición.

## Dirige una acción a una instancia

Pasa la ruta de la instancia para ejecutar una acción. Para una instancia raíz, utiliza una tupla de un solo componente:

```python
view = await session.perform_action(
    instance_id=("home",),
    actor=actor,
    action="confirm_quote",
    expected_revision=view.revision,
)
```

Varias instancias pueden usar el mismo nombre de acción. La sesión comprueba los permisos del actor y el estado actual de la instancia elegida.

## Expande una lista en grafos secundarios

Una `Expansion` crea un grafo secundario por cada elemento de una entrada de lista declarada. Define la expansión en un nodo automático. El entorno espera a que terminen los grafos secundarios antes de avanzar el proceso principal. La lista debe ser una tupla de identificadores de texto no vacíos y distintos.

Esto permite, por ejemplo, recopilar los datos y la aprobación de cada persona asegurada. La ruta de una instancia secundaria incluye los identificadores de sus padres y de la lista, por ejemplo `("policy", "insured", "Ana")`. Para sus acciones se utiliza la ruta completa.

## Almacenamiento y acceso

Usa `ComposedSession.start_durable(ref, instance_id=..., registry=..., actor=..., store=...)` con un `ExecutionStore`. Guarda `session.id` y pásalo a `ComposedSession.reopen(session_id, registry=..., store=...)` después de un reinicio. Pasa el objeto de grafo registrado a `add_graph`. Mantén en el registro todas las versiones de los grafos raíz en uso. La función que crea el grafo de un miembro debe reproducir el mismo grafo hijo para ese miembro en una versión dada del grafo padre.

El almacén confirma las entradas compartidas, las instantáneas de las instancias y los eventos bajo una sola revisión. Cada instancia usa los permisos de campos y acciones del actor. La aplicación decide quién accede a la composición y qué grafos puede añadir.

Consulta [ejemplos](./examples) para ver un ejemplo funcional de productos y listas compartidas. Los conceptos de [grafos](./graphs) y [sesiones](./sessions) se aplican a cada instancia.
