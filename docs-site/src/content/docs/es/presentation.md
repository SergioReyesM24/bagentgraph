---
title: Crea una interfaz de usuario
description: Convierte una vista de sesión autorizada en una proyección JSON estable para formularios y clientes.
group: guides
order: 30
shortTitle: Presentación
---

El núcleo separa la ejecución del flujo de su presentación. Llama a `session.observe(actor=actor)` para obtener una vista filtrada por permisos y después usa `Presentation` y `present` para generar una proyección JSON para un formulario, una API u otro cliente.

## Describe campos y acciones

Asocia cada clave de campo a una etiqueta, grupo y tipo de visualización. Usa la misma configuración para nombrar los botones de acción y las instancias del grafo:

```python
from business_graph.presentation import FieldPresentation, Presentation, present

presentation = Presentation(
    groups={"property": "Vivienda", "quote": "Presupuesto"},
    fields={
        "property.area_m2": FieldPresentation("Superficie", "property", "number"),
        "policy.premium_eur": FieldPresentation("Prima", "quote", "number"),
    },
    actions={"confirm_quote": "Confirmar presupuesto"},
)

view = await session.observe(actor=actor)
document = present(view, presentation)
```

El resultado incluye la versión del esquema, la revisión y el estado de la sesión, los grupos de campos, las acciones disponibles, las instancias y los avisos. Los campos compartidos aparecen una vez. Las salidas y acciones de cada instancia conservan su ruta. Si falta la propiedad `value`, no se ha proporcionado el campo. `null` explícito sí representa un valor.

`present` procesa una vista autorizada. La aplicación autentica al llamador y comprueba la titularidad antes de devolverla. Usa la vista asociada al actor para la respuesta de la API y evita serializar el estado interno de una sesión.

## Conecta un cliente de navegador

La demo opcional de FastAPI y React del repositorio muestra un adaptador HTTP para una sesión compuesta de seguros. Instala la dependencia opcional del servidor desde la raíz del proyecto e inicia la API local:

```sh
python -m pip install -e ".[demo]"
python -m uvicorn examples.presentation.app:app --host 127.0.0.1 --port 8765
```

En otra terminal, instala las dependencias de la interfaz de la demo e inicia Vite:

```sh
npm --prefix examples/presentation/frontend ci
npm --prefix examples/presentation/frontend run dev -- --port 4173 --strictPort
```

Abre `http://127.0.0.1:4173`. Las rutas de la demo (`/api/sessions/...`) y sus estructuras JSON muestran un posible adaptador HTTP. Cada aplicación define su propio protocolo HTTP. La demo usa identidades y datos ficticios. En producción, cada aplicación aporta su autenticación, política de titularidad y control de acceso a diagnósticos.

La demo puede incluir un chat compartido y un inspector local de grafos. Consulta [ejemplos](./examples) para ver la configuración. Lee [sesiones](./sessions) para conocer los permisos de actor y las revisiones de la vista JSON.
