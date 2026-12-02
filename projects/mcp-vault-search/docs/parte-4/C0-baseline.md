# C0 · Línea base de la parte 4

Verificación local del 30 de noviembre de 2026. Se puede repetir desde `projects/mcp-vault-search` antes de incorporar un backend.

## De qué versión partimos

| Referencia | Evidencia |
| --- | --- |
| Código de la parte 3 | Tag anotado `tutorial-3`, objeto `ab7295ec4842f9cbe663cf78495529cefdf4effc`, commit `618f86cf94a3f966e44b3105d50a858a1f0f657b`. |
| Base técnica de C0 | `master` local en `03f06ccc247db55cd1e7e38236fdc47b8ae0c650`. Las cuatro diferencias desde el tag corresponden al notebook, sus instrucciones, la nota del checkpoint y la evidencia de ejecución. Código, corpus, lockfile, Dockerfile y pruebas coinciden. |
| Parte 3 editorial | Seis pasos, cliente Claude Code desde VS Code, transporte stdio. La PR #7 se integró en `62deeff734c03dbce0eb31eb79e5af30ee1c0133` el 29 de noviembre a las 20:21 de Ciudad de México. El Markdown local y el integrado tienen el blob `ef640c44f6e568109f224f92f5471c1a769659e2`. La entrega editorial deja pendiente confirmar la publicación en el foro. |
| Prototipo local previo | `codex/parte-4-persistencia` en `b38ea7cd714557951a83ae065e658c7718d68c06`, cuatro commits después de la base de C0. Incluye Compose para la base, migración, sincronizador, verificador PostgreSQL y una propuesta de despliegue. Su servidor MCP aún usa archivos e índice en memoria. |

La parte 3 promete trasladar el conjunto a Azure, guardar notas y embeddings y consultar desde un cliente MCP remoto. El paquete editorial usa una copia editada en la captura de resultados. El corpus de referencia para C0 son los doce Markdown originales de `examples/vault`. [Texto integrado de la parte 3](https://github.com/ricardogr07/theguildit-content/blob/62deeff734c03dbce0eb31eb79e5af30ee1c0133/tutoriales/mcp-servidor-busqueda-vault/parte-3/index.md) · [PR editorial #7](https://github.com/ricardogr07/theguildit-content/pull/7)

## Pruebas ejecutadas

En Windows, con un entorno nuevo creado desde el lockfile y la caché offline, Python 3.11.14 pasó las 118 pruebas de `unittest`. Las pruebas de stdio incluyen el ejecutable instalado y un sustituto del modelo para los casos de error. La comprobación Docker siguiente sí usó los pesos reales en CPU.

| Imagen Linux/amd64 local | Verificación del contenido contra el checkout limpio | Recorrido MCP sin red |
| --- | --- | --- |
| `guildit-mcp-vault:tutorial-3-checkpoint` (`06a93b123401`) | Falló en la huella de `vault.py`. | Pasó. [Resultado del checkpoint histórico](evidencia/c0-mcp.json) |
| `mcp-vault-search:colab-part3` (`59f607fc47ce`), la imagen identificada en la ejecución integrada del notebook | Pasó con Python 3.11.14, PyTorch CPU y el modelo incluido en la revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. [Inspección de imagen](evidencia/c0-imagen.json) | Pasó. [Resultado con fuentes LF](evidencia/c0-mcp-lf.json) |

Las huellas SHA-256 de `vault.py` explican el fallo. El blob de Git y el archivo del worktree con LF dan `6503711a1e4fb6180d47268030db572d5d68218cb37d2dae2df9b7cb7b3a0318`. Al representar el mismo texto con CRLF resulta `d3482fbfc8c619aa6ee3b5a9d4909d046fb5d776cadbff58f7301f99d98e0306`, la huella registrada en la imagen histórica. C0 toma la imagen LF como referencia para comparar código instalado y comportamiento. El [reporte original](../tutorial-3-validation.json) y la [ejecución del notebook](../docker-notebook-integrated-validation.json) identifican las dos imágenes.

En ambos recorridos Docker, las tres herramientas respondieron por stdio con la copia temporal montada en solo lectura. El control literal `MCP` dio cinco coincidencias y la pregunta completa dio cero. La búsqueda semántica recuperó primero `busqueda-semantica.md`, líneas 1–5, con similitud 0.4610. Se comprobó la exclusión de fragmentos tras edición y borrado, la reconstrucción al reiniciar y el rechazo de una ruta externa. La evidencia corresponde a una consulta funcional. El 2/4 del conjunto histórico y los estados de G3–G6 mantienen el alcance documentado en el [checkpoint](../tutorial-3-checkpoint.md).

### Repetir localmente

Con las imágenes ya cargadas y Python y dependencias disponibles en la caché de uv, estos comandos escriben los reportes nuevos en la carpeta temporal del usuario. Los ID completos están en los JSON enlazados. En otra máquina se puede construir el objetivo `ready` desde el checkout fijado y registrar el ID que se obtenga.

```powershell
git rev-parse 'tutorial-3^{commit}'
git diff --name-status tutorial-3 03f06ccc247db55cd1e7e38236fdc47b8ae0c650
uv run --offline --locked --python 3.11 python -m unittest discover -s tests -q
$imagen = 'sha256:59f607fc47ce01c21157f7f5133d30280179690b3b1e323573f8a55477e7a78c'
$salida = Join-Path ([IO.Path]::GetTempPath()) ('guildit-c0-' + [guid]::NewGuid())
uv run --offline --locked --python 3.11 python scripts/verify_docker_image.py --image $imagen --cpu --bundled-model --output "$salida/imagen.json"
uv run --offline --locked --python 3.11 python scripts/verify_docker_mcp.py --image $imagen --output "$salida/mcp.json"
```

## Referencias para las siguientes pruebas

**PostgreSQL local.** El reporte en `b38ea7c` registra PostgreSQL 16.14, pgvector 0.8.2, 12 notas, 22 fragmentos de 384 dimensiones y una huella de filas idéntica después de recrear el contenedor. También registra idempotencia, cambios, bajas y rollback ante UTF-8 inválido. Son resultados de ese prototipo. C1 usará estos casos como referencia y medirá por separado el resultado con PostgreSQL y Qdrant, incluido el aislamiento de fuentes y los fallos entre escrituras. La corrida de C0 no ejercitó Qdrant. La evidencia puede consultarse desde el monorepo con `git show b38ea7c:projects/mcp-vault-search/docs/parte-4-persistencia.md`.

**Wikipedia en español.** La API de MediaWiki devolvió la página 39325 de Wikipedia en español, artículo «PostgreSQL», revisión 163987967 del 7 de diciembre de 2024. Leímos en memoria los 25 320 bytes UTF-8 del wikitext del slot principal. Su SHA-1 coincide con el informado por la API (`9fde9e94c2e6b1d341be1138934675b7b5432b51`). El SHA-256 de esos bytes es `bf497b4e9ada009f68390d7d18474b849c3ead5d90bacc298af958bfbf75a24d`. La huella del Markdown derivado se calculará después de aplicar la extracción versionada. [Consulta reproducible por revisión](https://es.wikipedia.org/w/api.php?action=query&prop=revisions&revids=163987967&rvslots=main&rvprop=ids%7Ctimestamp%7Csha1%7Ccontent%7Ccontentmodel&format=json&formatversion=2) · [Revisión con historial y atribución](https://es.wikipedia.org/w/index.php?oldid=163987967)

**Wikipedia en inglés.** La API devolvió la página 15271, artículo «Information retrieval», revisión 1265468342 del 27 de diciembre de 2024. Leímos 29 168 bytes UTF-8 de wikitext y verificamos su SHA-1 contra la API (`0be2eb74a751fadc4cecdb3c95b043679f654237`). El SHA-256 de esos bytes es `24985c5cac057e94c37e242f34ffffe5ab1feb5785e5da0546e9b9285e6e30cd`. C3 calculará la huella del Markdown derivado. [Consulta reproducible por revisión](https://en.wikipedia.org/w/api.php?action=query&prop=revisions&revids=1265468342&rvslots=main&rvprop=ids%7Ctimestamp%7Csha1%7Ccontent%7Ccontentmodel&format=json&formatversion=2) · [Revisión con atribución](https://en.wikipedia.org/w/index.php?oldid=1265468342)

**Código del propio repositorio.** Sobre la base técnica `03f06ccc247db55cd1e7e38236fdc47b8ae0c650`, la selección inicial de archivos regulares (Python y Markdown en `projects/` más el `README.md` raíz) tiene 66 candidatos antes de revisar las exclusiones. Desde la raíz, `git ls-tree -r 03f06ccc247db55cd1e7e38236fdc47b8ae0c650 -- projects/mcp-vault-search/src/mcp_vault_search/server.py` identifica el blob `2bdae82595ce72fc34c6f89941f6b1c347aeac1d`. Esta comprobación fija una entrada real para C3. La escritura en los dos servicios y el disparo automático quedan para sus checkpoints. [Archivo en ese commit](https://github.com/ricardogr07/theguildit-repos/blob/03f06ccc247db55cd1e7e38236fdc47b8ae0c650/projects/mcp-vault-search/src/mcp_vault_search/server.py)
