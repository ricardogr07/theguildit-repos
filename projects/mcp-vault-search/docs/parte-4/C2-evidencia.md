# C2 · MCP por stdio sobre el corpus persistente

El servidor instalado selecciona el modo persistente con `VAULT_BACKEND=persistent`. `read_note` y `search_notes` leen solo de PostgreSQL. `search_semantic` calcula el embedding de la consulta con MiniLM, pide a Qdrant una búsqueda exacta por coseno y recupera los fragmentos por ID en PostgreSQL. El mismo snapshot queda protegido durante la búsqueda y la recuperación del texto.

El valor predeterminado de `VAULT_BACKEND` es `files`. `VAULT_SEMANTIC=1` habilita la tercera herramienta en ambos modos. En modo persistente se usa el catálogo como origen de rutas lógicas sensibles a mayúsculas y se normalizan CRLF y CR a LF para la lectura y las líneas de búsqueda literal.

## Resultado local del 30 de noviembre de 2026

Base de C1 `242e51b`. Código de C2 probado en `95dfababde9537a58ce98d2513c8dd15ac77cc5d`. Windows, Python 3.11.14, PostgreSQL 16.14, Qdrant 1.20.1 y MCP SDK 2.3.0. La corrida comprobó que el módulo y el ejecutable utilizados pertenecían al worktree de C2.

| Check | Resultado |
| --- | --- |
| Paridad de la CLI MCP | El ejecutable instalado listó las mismas tres herramientas de solo lectura en ambos modos. Con las 12 notas y MiniLM en CPU offline, ambos devolvieron las mismas cinco coincidencias literales para «MCP», cero coincidencias literales para la pregunta de control, el mismo texto de la nota y los mismos cinco fragmentos semánticos, con el mismo orden, líneas y puntajes redondeados. |
| QA independiente | Pasaron seis pruebas por stdio con PostgreSQL y Qdrant reales y un modelo determinista. Cubrieron límites, truncado, Unicode, nota ausente, índice vacío recuperable, más de 50 empates, edición y borrado después de publicar, publicación concurrente y recuperación ante fallo de Qdrant. |
| Integración repetida por Codex | 12 pruebas aprobadas. Seis de persistencia de C1 y seis de MCP de C2, contra ambas bases. |
| Suite habitual | 152 pruebas aprobadas con almacenamiento. En el entorno base, 124 aprobadas y 28 omitidas por depender del extra. El wheel y la distribución fuente se construyeron con `uv build --offline`. |
| Regresión Docker de la Parte 3 | Se reconstruyó la imagen CPU `ready` y se verificaron los archivos instalados. El modo de archivos pasó las tres llamadas MCP por stdio sin red. Imagen `sha256:abbaa355564449ebd78f44723dae5ce3e10d98a1c1067aa1a132d69906627b67`. |
| Qdrant pausado | Con el contenedor Qdrant pausado, la búsqueda semántica reportó el fallo y PostgreSQL siguió atendiendo lectura y búsqueda literal. Tras reanudar Qdrant, la misma sesión MCP volvió a devolver exactamente los resultados anteriores. |
| Modo persistente sin vault | Se lanzó la sesión con `VAULT_PATH` apuntando a una carpeta inexistente. Las tres herramientas respondieron con el corpus persistido. |

La consulta «¿Cómo encuentro algo que escribí con otras palabras?» devolvió este orden en ambos modos.

| Fragmento | Líneas | Similitud |
| --- | --- | ---: |
| `busqueda-semantica.md` | 1–5 | 0.4610 |
| `fragmentos.md` | 5–7 | 0.3634 |
| `busqueda.md` | 1–5 | 0.2895 |
| `fragmentos.md` | 1–3 | 0.2660 |
| `datos-y-privacidad.md` | 7–7 | 0.2437 |

La prueba TDD del ejecutable falló inicialmente porque la opción persistente todavía intentaba abrir la ruta local inexistente. Tras conectar el backend, el mismo caso devolvió el diagnóstico de configuración de PostgreSQL y la sesión siguió respondiendo. La revisión crítica comprobó que las dependencias opcionales se cargan cuando hacen falta, que la consulta de Qdrant usa pares completos de fuente y generación y que la publicación no corta una consulta en curso.

El tiempo de espera de Qdrant se aplica a cada petición. Cubrir un empate grande puede requerir varias peticiones mientras se mantiene protegido el snapshot.

## Repetir el recorrido

Desde `projects/mcp-vault-search`, seguir la [preparación de C1](C1-evidencia.md#repetir-desde-un-proyecto-compose-limpio) para instalar los extras, levantar un proyecto Compose descartable y configurar sus endpoints. Mantener ese proyecto activo para la siguiente comprobación. Con los pesos disponibles en caché, `HF_HUB_OFFLINE=1` y `TRANSFORMERS_OFFLINE=1` permiten repetir la prueba sin acceder al Hub.

```powershell
uv run --no-sync python -m unittest discover -s tests/integration -v
uv run --no-sync python -m mcp_vault_search.ingest vault examples/vault
uv run --no-sync python -m scripts.verify_persistent_mcp
```

El [verificador](../../scripts/verify_persistent_mcp.py) abre ambos modos mediante el ejecutable instalado y compara el contenido completo de las respuestas. En un proyecto descartable propio, `--pause-qdrant-in-project $env:GUILDIT_COMPOSE_PROJECT` agrega una comprobación con el contenedor Qdrant temporalmente pausado. El verificador reanuda el contenedor al terminar la comprobación.

Para arrancar el servidor persistente desde esa misma terminal:

```powershell
$env:VAULT_BACKEND = 'persistent'
$env:VAULT_SEMANTIC = '1'
uv run --no-sync mcp-vault-search
```
