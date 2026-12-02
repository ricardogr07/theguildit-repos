# C1 · Ingesta local con PostgreSQL y Qdrant

C1 implementa la importación explícita de un vault Markdown. PostgreSQL conserva los documentos UTF-8, fragmentos y la versión activa de cada fuente. Qdrant conserva un vector de 384 dimensiones por fragmento, con el mismo ID. La CLI verifica los puntos antes de activar la generación. Las herramientas MCP pasan a usar estos almacenes en C2.

## Resultado local del 30 de noviembre de 2026

Base aprobada `5c5d5d2`. La corrida independiente con ambas bases y MiniLM probó el código del commit `1ad75ba548c5b0a1648e6807bcc4dcb3f498724a`. Windows, CPython 3.11.14, Docker Compose 5.1.4, PostgreSQL 16.14 y Qdrant 1.20.1. Compose arrancó ambos servicios con volúmenes nuevos e imágenes fijadas por digest. Las pruebas de este registro usaron proyectos descartables.

| Comprobación | Resultado |
| --- | --- |
| Suite sin extras | 118 pruebas aprobadas. Las 17 específicas de almacenamiento se omitieron por diseño. La ayuda de la CLI abrió sin dependencias opcionales. |
| Suite con almacenamiento | 135 pruebas aprobadas. `uv build --offline` produjo el wheel y la distribución fuente. Ruff pasó en los archivos nuevos. |
| Regresión Docker de la Parte 3 | Se reconstruyó `ready` con el lockfile actualizado. Pasó la verificación de los archivos instalados y el ensayo de las tres herramientas por stdio sin red. Imagen `sha256:4c4a265203d43e3647892a9f43a8f76ce3bb77247b25c6592ac8cc17609fb094`. |
| Integración de QA | 6 pruebas aprobadas contra ambos servicios. La ejecución independiente de integración repitió las seis con el mismo resultado. |
| Primera importación por CLI | 12 notas, 22 fragmentos, 22 embeddings calculados y generación activada. |
| Repetición exacta | Misma generación, mismos 22 puntos, 0 embeddings calculados y ninguna activación nueva. |
| Paridad con el índice local | Los bytes, SHA-256, rutas, texto, líneas e IDs correspondieron al corpus original. 22 vectores de 384 dimensiones. La máxima diferencia absoluta frente a MiniLM en memoria fue `7.44e-9`, por debajo de la tolerancia `1e-5`. |

La generación observada en ambas ejecuciones fue `3306e9abb0e057facc5614444ecfdcea6c990b79dfdba2d7ffcd3aa34051f78b`. Se usó MiniLM en CPU y sin acceso al Hub, en la revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. El tokenizador avisó al evaluar un candidato de 163 tokens antes de dividirlo. El máximo de los fragmentos finales fue 121 tokens, dentro del límite de 128.

QA comprobó UTF-8 con CRLF, notas vacías, renombre, bajas, aislamiento de fuentes, colisión de rutas y reintentos. Una prueba focalizada comprobó que cambiar la configuración del fragmentador invalida los embeddings previos. Inyectó fallos después de una escritura parcial de Qdrant y antes de activar en SQL. En ambos casos la versión anterior siguió visible. Dos escritores de la misma fuente se serializaron y un lector en curso conservó sus fragmentos hasta terminar. La prueba de reintento también comprobó que recuperar una carga interrumpida publica una sola generación.

La revisión crítica detectó un fallo reproducible de las pruebas sin el extra `storage`. Se corrigió y se repitió la suite en un entorno sin extras. La primera corrida real de la CLI también falló al intentar usar el cliente de Qdrant como gestor de contexto. Se corrigió el cierre del cliente y se repitió el recorrido completo. Los rojos iniciales de los implementadores correspondieron a módulos ausentes. Los fallos de escritura y concurrencia se verificaron mediante inyección controlada en ambos servicios.

## Repetir desde un proyecto Compose limpio

Desde `projects/mcp-vault-search` en PowerShell. La instalación inicial y la descarga del modelo necesitan acceso a sus fuentes si la caché está vacía. Para repetir sin Hugging Face, establecer `HF_HUB_OFFLINE=1` y `TRANSFORMERS_OFFLINE=1` una vez disponibles los pesos de la revisión fijada.

```powershell
uv sync --locked --python 3.11 --extra storage --extra semantic
if ($LASTEXITCODE -ne 0) { throw 'No se instaló el entorno de C1' }

$env:GUILDIT_COMPOSE_PROJECT = 'guildit-c1-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$env:GUILDIT_POSTGRES_PASSWORD = [guid]::NewGuid().ToString('N')
$compose = @('compose', '-p', $env:GUILDIT_COMPOSE_PROJECT, '-f', 'compose.storage.yaml')
docker @compose up -d --wait
if ($LASTEXITCODE -ne 0) { throw 'Compose no inició ambos almacenes' }

$dbPort = (docker @compose port db 5432).Split(':')[-1]
$qdrantPort = (docker @compose port qdrant 6333).Split(':')[-1]
$env:GUILDIT_POSTGRES_DSN = "host=127.0.0.1 port=$dbPort dbname=guildit user=guildit password=$env:GUILDIT_POSTGRES_PASSWORD"
$env:GUILDIT_QDRANT_URL = "http://127.0.0.1:$qdrantPort"

uv run --no-sync python -m unittest discover -s tests/integration -v
uv run --no-sync python -m mcp_vault_search.ingest vault examples/vault
uv run --no-sync python -m mcp_vault_search.ingest vault examples/vault
uv run --no-sync python -m scripts.verify_storage_c1

docker @compose down
```

El [verificador](../../scripts/verify_storage_c1.py) compara la generación activa con el índice local en CPU. El importador necesita una carpeta estable durante el recorrido y rechaza vaciar una fuente sin `--allow-empty`. `down` conserva los volúmenes de ese proyecto. Si los creaste exclusivamente para esta comprobación, puedes quitarlos con `docker @compose down -v`.

La validación de C1 cubre las dos bases, la CLI y la paridad de los datos. La consulta por MCP sobre la versión persistente se verifica en C2.
