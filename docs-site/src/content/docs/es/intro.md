---
title: ¿Qué es Business Agent Graph?
description: Ejecuta grafos en Python con permisos por campo, recálculo según dependencias y sesiones con control de revisión.
group: start
order: 10
shortTitle: Introducción
lead:
  - "Business Agent Graph es una biblioteca asíncrona de Python que ejecuta flujos definidos como grafos. Cada nodo declara qué campos lee y escribe. Cada sesión registra los valores de los campos, las acciones disponibles y la revisión que debe indicar quien envíe un cambio."
---

## Qué hace la biblioteca

- Valida cambios en las entradas y recalcula los resultados que dependen de ellas cuando es seguro volver a ejecutar los nodos afectados. [Grafos](./graphs)
- Aplica los permisos sobre campos y acciones en cada solicitud. Rechaza las escrituras con una revisión obsoleta. [Sesiones](./sessions)
- Comparte campos entre grafos y registra las acciones y los resultados de cada instancia. [Composición](./composition)
- Almacena instantáneas y eventos por revisión. Reabre una ejecución con la versión de grafo que tiene registrada. [Persistencia](./persistence)

La aplicación autentica a los usuarios, asigna los permisos de cada `Actor` y comprueba quién puede acceder a cada ejecución. [Herramientas para agentes](./agent-tools)
