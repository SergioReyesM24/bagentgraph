# Demo de presentación

La demo local tramita seguros ficticios con un actor asignado por la aplicación. Usa sesiones en memoria por defecto y admite PostgreSQL. FastAPI es un adaptador opcional. React consume la misma vista JSON que puede utilizar otro cliente.

## Ejecutar en Windows

Instala Python 3.12 y Node.js 22. Desde la raíz del proyecto:

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -e '.[test,demo]'
.venv/Scripts/python.exe -m uvicorn examples.presentation.app:app --host 127.0.0.1 --port 8765
```

En otra terminal, desde la raíz:

```powershell
Set-Location examples/presentation/frontend
npm.cmd ci
npm.cmd run dev -- --port 4173 --strictPort
```

Abre [la demo local](http://127.0.0.1:4173). Introduce una fecha de 1955 para ver el aviso de Vida y una fecha de 1985 para habilitar ambas confirmaciones. Cada confirmación se aplica a su producto. Para reducir el grupo, guarda una lista como `Eva, Ana` en Personas aseguradas.

En otros sistemas, usa `.venv/bin/python` y `npm`.

## Reabrir solicitudes con PostgreSQL

Instala el extra `postgres` y configura el DSN de una base de datos local para la demo. El backend aplica el esquema al arrancar.

```powershell
.venv/Scripts/python.exe -m pip install -e '.[test,demo,postgres]'
$env:BUSINESS_GRAPH_POSTGRES_DSN = 'host=127.0.0.1 dbname=insurance_demo user=postgres'
.venv/Scripts/python.exe -c "import asyncio, uvicorn; asyncio.run(uvicorn.Server(uvicorn.Config('examples.presentation.app:app', host='127.0.0.1', port=8765)).serve(), loop_factory=asyncio.SelectorEventLoop)"
```

En Linux y macOS puedes usar el comando habitual de Uvicorn con la misma variable de entorno. Guarda un dato por formulario y otro por chat. Tras reiniciar el backend con el mismo DSN, recarga la URL de la solicitud. El parámetro `session` conserva el identificador y el navegador recupera los datos, el estado de cada producto y la revisión. Los mensajes visibles del chat pertenecen a la pantalla.

## Contrato JSON v1

| Operación | Petición |
|-----------|----------|
| Iniciar la demo | `POST /api/sessions` |
| Consultar | `GET /api/sessions/{id}` |
| Aportar datos | `PATCH /api/sessions/{id}/data` con `expectedRevision` y una lista `changes` de objetos con `ref` y `value` |
| Ejecutar una acción | `POST /api/sessions/{id}/actions` con `expectedRevision`, la ruta `instanceId` y el `name` anunciado |

Las respuestas correctas llevan la vista completa con `schemaVersion`, `revision`, grupos, instancias, acciones y avisos. Una referencia de campo tiene `key`, `entity` y `scope`. Un campo puede tener valor explícito `null` o carecer de la propiedad `value`. Los datos compartidos tienen `instanceId: null`. Los resultados de instancia y las acciones usan la ruta de su instancia. El cliente recibe un HTTP 409 con `code: "revision_conflict"` y `view` cuando debe revisar un borrador frente a la revisión vigente.

## Pruebas

Desde la raíz, ejecuta `.venv/Scripts/python.exe -X dev -m pytest -q -W error`. Para las pruebas de navegador, detén los servidores de la demo si siguen abiertos y ejecuta estos comandos desde el frontend:

```powershell
npx.cmd playwright install chromium
npm.cmd run build
npm.cmd run test:e2e
```

Playwright inicia y detiene los dos servidores para la prueba.

Para la prueba de integración, configura `BAGENTGRAPH_TEST_POSTGRES_DSN` con una base donde el usuario pueda crear esquemas y ejecuta `.venv/Scripts/python.exe -m pytest -q tests/test_composed_postgres.py`. La prueba cierra una instancia del backend y abre otra con un pool y un registro de grafos nuevos.

## Chat compartido y Azure OpenAI

El chat usa la misma sesión que el formulario. La demo local interpreta mensajes sencillos como `La vivienda tiene 140 m2` o `Mi fecha es 1945-05-01`. El agente tiene permisos delegados para fecha y superficie; confirma la persona desde el formulario. El historial visible del chat vive en la pantalla y cada turno consulta el estado de la sesión.

El servidor arranca con el agente determinista para que las pruebas no dependan del proveedor. Para seleccionar Azure, instala el extra opcional y configura el entorno del servidor antes de arrancar Uvicorn.

```powershell
.venv/Scripts/python.exe -m pip install -e '.[test,demo,azure]'
$env:BUSINESS_GRAPH_CHAT_PROVIDER = 'azure'
$env:AZURE_OPENAI_ENDPOINT = 'https://YOUR-RESOURCE.openai.azure.com/openai/v1'
$env:AZURE_OPENAI_DEPLOYMENT = 'YOUR-DEPLOYMENT-NAME'
# AZURE_OPENAI_API_KEY debe estar cargada en este proceso desde el almacén de credenciales.
.venv/Scripts/python.exe -m uvicorn examples.presentation.app:app --host 127.0.0.1 --port 8765
```

Con Azure, usa datos ficticios en esta demo. El servidor envía el mensaje y los resultados de herramientas autorizados al endpoint configurado. No envía la clave al navegador. Si falta configuración, el modo Azure falla durante el arranque. Un error de proveedor durante el turno devuelve la vista vigente para reflejar cualquier cambio ya guardado.

`POST /api/sessions/{id}/chat` recibe `message` y `expectedRevision`. Devuelve `reply` y `view`. Ante un conflicto devuelve la vista vigente y no reenvía escrituras. Playwright fija el proveedor determinista para sus recorridos.

## Inspector local

Inicia Uvicorn con la variable `BUSINESS_GRAPH_INSPECTOR=1` y abre [el inspector de la demo](http://127.0.0.1:4173/?inspect=1). La vista permite elegir una instancia y un nodo, consultar sus dependencias, copiar Mermaid y recorrer las revisiones del historial. Esta opción habilita el diagnóstico para el servidor local de demostración. Si integras el inspector en una aplicación con varios usuarios, aplica autorización de diagnóstico por separado en tu adaptador.

| Lectura | Ruta |
|---------|------|
| Ejecución o definición | `GET /api/sessions/{id}/inspection?view=runtime` o `?view=definition` |
| Mermaid como texto | Añadir `format=mermaid` a la misma ruta |
| Eventos | `GET /api/sessions/{id}/inspection/events?limit=25` |

La página de eventos devuelve `throughRevision` y `nextCursor`. Para continuar usa la misma `throughRevision` como parámetro `through` y envía la revisión y posición del cursor como `afterRevision` y `afterPosition`. Los identificadores de actor, instancia y campo permiten diagnosticar la ejecución. El historial omite los valores de los campos y las excepciones internas. PostgreSQL conserva los eventos confirmados entre reinicios.
