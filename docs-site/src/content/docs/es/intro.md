---
title: ¿Qué es Business Agent Graph?
description: Descubre qué ofrece Business Agent Graph y cómo recorrer la documentación.
group: start
order: 10
shortTitle: Introducción
lead:
  - "Business Agent Graph es un entorno de ejecución en Python para flujos de trabajo de negocio en los que pueden colaborar personas y agentes de IA. Define un proceso como un grafo de nodos, los datos que cada nodo lee y escribe y las acciones disponibles para cada actor. El entorno valida las modificaciones, ejecuta el trabajo afectado y devuelve una vista con revisión, filtrada según los permisos del actor."
  - "Empieza con un flujo ejecutable y sigue su recorrido por las reglas de negocio, los permisos de los actores, el acceso de los agentes y el almacenamiento duradero."
---

## Qué puedes construir

- **Flujos para personas y agentes:** concede a cada actor permisos explícitos sobre campos y acciones para que colaboren en una sesión.
- **Procesos de negocio reactivos:** declara las dependencias de cada nodo para invalidar y recalcular los resultados afectados por los cambios.
- **Flujos compuestos:** combina grafos que comparten campos y mantiene las acciones y los resultados asociados a cada instancia.
- **Ejecuciones duraderas:** almacena instantáneas y eventos por revisión y vuelve a abrir una ejecución con su versión de grafo registrada.

El núcleo es una biblioteca asíncrona de Python. Los adaptadores y ejemplos opcionales añaden PostgreSQL, HTTP, React e integraciones con agentes.

## Cómo usar esta documentación

1. Sigue la [guía rápida](./quickstart) con una instalación de Python 3.12 o posterior.
2. Lee [grafos](./graphs) y [sesiones](./sessions) para entender las entradas, el recálculo, los permisos y las revisiones.
3. Elige entre las guías de [herramientas para agentes](./agent-tools), [persistencia](./persistence) y [presentación](./presentation) para tu aplicación.
4. Consulta la [referencia de la API](./api) para ver los tipos y métodos públicos.

La aplicación sigue siendo responsable de autenticar a los usuarios, calcular los permisos de cada `Actor` y comprobar quién puede acceder a cada ejecución.
