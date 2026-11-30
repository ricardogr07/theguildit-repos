# Parte 4 · Persistencia local y propuesta para Azure

**Decisión pendiente de Ricardo.** Una VM Linux con Docker Compose permite reutilizar la imagen CPU de la parte 3. Este primer incremento demuestra la importación a PostgreSQL. Hoy las tres herramientas MCP siguen leyendo el vault por el recorrido existente y el cliente sigue usando `stdio`.

## Punto de partida

La rama técnica parte de `master` en `03f06ccc247db55cd1e7e38236fdc47b8ae0c650`. El tag anotado `tutorial-3` resuelve a `618f86cf94a3f966e44b3105d50a858a1f0f657b`. Entre ambos solo cambiaron documentación, notebook y evidencia. El checkpoint registró 782 794 208 bytes para su imagen, el modelo `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` en la revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42` y un recorrido MCP offline. El baseline histórico sigue siendo 2/4. Los cierres administrativos G3–G6 no acreditan aprobaciones técnicas. El checkpoint estable `tutorial-2-stable` es una decisión independiente. [Checkpoint técnico](https://github.com/ricardogr07/theguildit-repos/tree/618f86cf94a3f966e44b3105d50a858a1f0f657b/projects/mcp-vault-search)

La PR editorial #7 se integró el 29 de noviembre de 2026 a las 20:21 en Ciudad de México. El Markdown inspeccionado coincide con el blob integrado `ef640c44f6e568109f224f92f5471c1a769659e2`. Sus seis pasos terminan en Claude Code desde VS Code. La captura de la copia editada documenta un caso distinto al corpus original. La ficha acredita preparación para envío manual. La publicación en el foro sigue sin confirmación. [PR editorial #7](https://github.com/ricardogr07/theguildit-content/pull/7)

## Primer incremento

| Pieza | Entrega |
| --- | --- |
| `sql/001_notes.sql` | Una tabla de notas con ruta relativa, Markdown completo, SHA-256 comprobado contra los bytes UTF-8, nombre y revisión del modelo. Otra guarda texto de cada fragmento, ordinal, líneas inclusivas desde 1 y `vector(384)`. La clave foránea elimina sus fragmentos al retirar la nota. |
| `src/mcp_vault_search/postgres_sync.py` | Importación explícita de una carpeta completa en una base dedicada. Usa el fragmentador y la validación de embeddings del proyecto. Guarda también las notas vacías. |
| `compose.postgres.yaml` | Base local fijada por digest, con volumen, comprobación de disponibilidad y puerto dinámico restringido a loopback. El importador de este incremento corre en el host. |
| `scripts/verify_postgres.py` | Compara el texto, huellas, modelo, fragmentos, líneas y vectores con los doce originales. Compara los primeros cinco resultados SQL con la búsqueda en memoria. Prueba cambios en un esquema temporal que revierte al terminar. |

Cada importación toma un bloqueo entre escritores antes de leer el directorio. Omite el recálculo si coinciden SHA-256, modelo y revisión. Para una edición, sustituye la nota y sus fragmentos en la misma transacción. Para un borrado, retira la ruta ausente después de recorrer la carpeta completa. Un error de lectura, decodificación o escritura revierte el lote. Se excluyen enlaces. Un directorio vacío requiere `--allow-empty` para vaciar una base poblada. Las notas en disco deben permanecer estables durante la importación. La base representa la última sincronización confirmada. Un cambio futuro del algoritmo de fragmentación requerirá reindexar.

### Repetir la prueba local

Desde `projects/mcp-vault-search`, con PowerShell, Docker Compose y `uv`. Usa un proyecto Compose y un archivo de contraseña exclusivos para esta prueba. Mantén ese archivo mientras conserves el volumen. Elige una carpeta estable y completa para importar. La primera preparación de dependencias y pesos requiere acceso a sus repositorios o una caché previa de la revisión fijada.

```powershell
uv sync --locked --python 3.11 --extra postgres --extra semantic
$env:VAULT_DB_PASSWORD_FILE = [IO.Path]::GetTempFileName()
[IO.File]::WriteAllText($env:VAULT_DB_PASSWORD_FILE, [guid]::NewGuid().ToString('N'))
$compose = @('compose', '-p', 'guildit-p4-local', '-f', 'compose.postgres.yaml')
docker @compose up -d --wait db
Get-Content -Raw -Encoding utf8 sql/001_notes.sql | docker @compose exec -T db psql -X -1 -v ON_ERROR_STOP=1 -U postgres -d vault -f -
$env:PGHOST = '127.0.0.1'
$env:PGPORT = ((docker @compose port db 5432) -split ':')[-1]
$env:PGDATABASE = 'vault'
$env:PGUSER = 'postgres'
$env:PGPASSWORD = [IO.File]::ReadAllText($env:VAULT_DB_PASSWORD_FILE)
$env:OMP_NUM_THREADS = '2'
$env:MKL_NUM_THREADS = '2'
.\.venv\Scripts\python.exe -m mcp_vault_search.postgres_sync examples/vault
.\.venv\Scripts\python.exe -m scripts.verify_postgres
docker @compose up -d --wait --force-recreate db
$env:PGPORT = ((docker @compose port db 5432) -split ':')[-1]
.\.venv\Scripts\python.exe -m scripts.verify_postgres --corpus-only
docker @compose down
```

Aplica el esquema una sola vez por base nueva. La segunda verificación debe producir la misma huella sin reimportar. `down` conserva el volumen. Para desechar una prueba, elimina exclusivamente el volumen de ese proyecto y su archivo de contraseña. Quita `PGPASSWORD` de la sesión al terminar.

### Evidencia del 29 de noviembre de 2026

- Windows con Python 3.11.14 y MiniLM en CPU, con `HF_HUB_OFFLINE=1` y los pesos en caché. PostgreSQL 16.14 y pgvector 0.8.2 en un contenedor Linux. La imagen de la base está fijada en Compose.
- Primera importación de los originales: 12 notas, 22 fragmentos, 384 dimensiones. Segunda importación en el esquema de prueba: 12 sin cambios y cero reescrituras. Los bytes del contenido coincidieron con cada archivo. Los vectores coincidieron con el índice de referencia dentro de una tolerancia absoluta de `1e-5`.
- El tokenizador avisó al medir un candidato de 163 tokens antes de dividirlo. En los 22 fragmentos finales se verificó un máximo de 121 tokens, dentro del límite de 128.
- La pregunta «¿Cómo encuentro algo que escribí con otras palabras?» recuperó primero `busqueda-semantica.md`, líneas 1–5, similitud 0.4610. Los cinco primeros coincidieron en ruta, líneas y puntaje redondeado. Es una prueba de paridad sobre una consulta. El baseline histórico proviene de otra evaluación.
- En una copia se editó una nota con CRLF, se borró otra y se añadió una vacía. Un archivo UTF-8 inválido al final del recorrido revirtió la edición previa. Tras corregirlo, desaparecieron los fragmentos de la versión anterior y de la nota borrada.
- El identificador del contenedor cambió de `b01645defcc4` a `5ed24fb0aa15`. Antes y después, la huella de todas las filas ordenadas, incluidos los vectores, fue `8b8922b91b78aef537d465bb738740a149213886df9e086dc53d28f9c17dd980`.
- La suite local pasó 119 pruebas, incluida la de directorios ilegibles y el recorrido MCP por `stdio`. La integración con PostgreSQL se ejecutó aparte. La prueba de recreación cubre la pérdida del contenedor. La pérdida del disco requiere restauración desde una copia externa.

## Arquitectura a revisión

**Recorrido propuesto.** Claude Code → HTTPS en Caddy → servidor MCP con MiniLM en CPU → PostgreSQL con pgvector. El LLM que invoca las herramientas sigue en el cliente o en su proveedor. El servidor calcula embeddings de consulta. Un trabajo puntual de importación usa la misma imagen y los mismos pesos. Solo el importador necesita el corpus montado en lectura. El servicio MCP usa un rol SQL con permiso de lectura. El importador usa otro con escritura, y la inicialización de la extensión queda en el rol de administración.

**Persistencia y operación.** Un volumen para PostgreSQL y otro para el estado TLS de Caddy. MCP e importador se pueden recrear a partir de su imagen. Una red privada de Compose conecta la base y la aplicación. En Azure se retira la publicación de puerto usada por el verificador local. Caddy publica 443 y utiliza 80 para redirección y validación ACME. Las credenciales se montan como secretos, con archivos del host de acceso restringido y fuera de Git. Proponemos copias `pg_dump -Fc` cifradas fuera de la VM, permisos de roles reproducibles y un ensayo de `pg_restore` en una base limpia con pgvector de la versión fijada. El operador asume parches de Linux, Docker y PostgreSQL, renovación y verificación de TLS, restauración y actualización ensayada de las imágenes. Un fallo de la VM interrumpe los dos servicios. [Docker Compose](https://docs.docker.com/compose/how-tos/startup-order/) · [Secretos](https://docs.docker.com/compose/how-tos/use-secrets/) · [Caddy](https://caddyserver.com/docs/automatic-https) · [Copias de PostgreSQL](https://www.postgresql.org/docs/16/backup-dump.html)

**Contratos MCP.** Conservar firmas, anotación de solo lectura, errores y bandera semántica. Para `search_notes`, recorrer líneas en orden estable de ruta y línea, comparar por `casefold`, respetar límite 1–50 y extracto de 500 caracteres. Para `read_note`, validar ruta relativa, reproducir normalización de fines de línea y truncado a 20 000 caracteres con el marcador existente. Para `search_semantic`, calcular el vector de consulta con la misma revisión y usar búsqueda exacta por coseno. Proyectar `path`, `text`, `score`, `line_start` y `line_end`, desempatar por ruta y ordinal y redondear después de ordenar. Con 22 fragmentos bastan consultas exactas. La revisión debe incluir índice vacío, errores de ruta, límites y sesión utilizable tras un error. [pgvector](https://github.com/pgvector/pgvector)

**Cliente y acceso.** Probar primero Claude Code, el cliente de la parte 3, con Streamable HTTP en `/mcp`. El SDK Python bloqueado en 2.3.0 admite ese transporte y Claude Code documenta una cabecera `Authorization: Bearer`. Para la demo sintética de un solo usuario proponemos un token aleatorio preacordado, rotación y comprobación en cada petición, con HTTPS y validación de `Origin` cuando el cliente lo envíe. El token se suministra desde el entorno y se excluye de logs y capturas. Verificar cliente y versión efectivos, negociación de transporte, listado, las tres llamadas, 401 con token ausente o inválido y 403 con origen prohibido. El flujo OAuth con descubrimiento y la compatibilidad con otros clientes requieren validación aparte. [Claude Code](https://code.claude.com/docs/en/mcp#option-1-add-a-remote-http-server) · [Transportes MCP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [Autorización MCP](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)

### Recursos y costo indicativo

Una VM Linux Ubuntu LTS x86-64, `Standard_B2s_v2` (2 vCPU, 8 GiB), un SSD estándar E6 LRS de 64 GiB para SO y volúmenes, una IPv4 pública Standard, NIC, VNet, subred y NSG en un grupo dedicado. DNS mediante un nombre existente. SSH con llave restringido a la IP del operador. Dimensionamiento provisional para este corpus. Medir memoria máxima, latencia con modelo frío y caliente y créditos de CPU antes de elegir la talla definitiva. La VM única evita mantener dos despliegues para esta demostración. Una base administrada tendría sentido si importaran alta disponibilidad y copias operadas por el proveedor. [Serie Bsv2](https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/general-purpose/bsv2-series) · [Discos administrados](https://learn.microsoft.com/en-us/azure/virtual-machines/disks-types)

Tarifas públicas de consumo consultadas el 29 de noviembre de 2026 para East US, Linux, USD, sin reservas ni Spot. Supuesto de 730 horas con el grupo activo. [Consulta de los tres precios en Azure Retail Prices](<https://prices.azure.com/api/retail/prices?$filter=armRegionName%20eq%20%27eastus%27%20and%20priceType%20eq%20%27Consumption%27%20and%20%28armSkuName%20eq%20%27Standard_B2s_v2%27%20or%20meterName%20eq%20%27E6%20LRS%20Disk%27%20or%20meterName%20eq%20%27Standard%20IPv4%20Static%20Public%20IP%27%29>)

| Recurso | Tarifa | USD por 730 h |
| --- | ---: | ---: |
| VM B2s v2 | 0.0832/h | 60.74 |
| IPv4 pública estática Standard | 0.005/h | 3.65 |
| Disco E6 LRS | 4.80/mes | 4.80 |
| **Base estimada** | | **69.19** |

El total excluye operaciones del disco, transferencia facturable, copias externas, DNS de pago e impuestos. La desasignación detiene el cargo de cómputo. Disco e IP reservada pueden seguir facturándose. Antes de desplegar, acordar región, presupuesto, horas de uso, propietario del DNS y retención de la copia. Al terminar, restaurar una copia de muestra, retirar el DNS y eliminar el grupo dedicado tras revisar su inventario. Comprobar que desaparecieron VM, disco e IP y revisar por separado la retención del backup externo. [API pública de precios](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices) · [Facturación por estado](https://learn.microsoft.com/en-us/azure/virtual-machines/states-billing) · [Retirada del grupo](https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/delete-resource-group)

## Etapas y puntos de revisión

| Etapa | Dependencia | Entrega y criterio para avanzar |
| --- | --- | --- |
| 1. Persistencia local | Checkpoint de la parte 3 | Importación y evidencia anteriores. Revisar reglas de sincronización. Siguiente cambio: conectar las tres herramientas al backend SQL y verificar paridad MCP por `stdio` y en una misma sesión tras editar o borrar. |
| 2. Compose completo | Contratos SQL verificados | Construir imagen CPU con el extra PostgreSQL y pesos fijados. Añadir servicio MCP e importador puntual. Probar checkout limpio, healthchecks, arranque sin descargar pesos en ejecución, recreación y restauración independiente. |
| 3. MCP remoto local | Servicios reproducibles | Probar HTTPS y autenticación con Claude Code, registrar versión, respuestas y rechazos. Revisar si el modelo de acceso de un usuario basta antes de hacerlo público. |
| 4. Azure | Etapa 3 y aprobación expresa del presupuesto y recursos | Desplegar la misma versión, repetir el recorrido con datos sintéticos, medir recursos y costo, ensayar recuperación y retirada del grupo. |
| 5. Checkpoint y editorial | Código y recorrido remoto verificados | Acordar un checkpoint nuevo, archivar la evidencia y preparar el tutorial en el repositorio editorial conforme a su proceso. La publicación tiene su propia aprobación. |
