# C3 · Wikipedia bilingüe y código del propio repositorio

C3 añade `ingest wikipedia` e `ingest codebase` al importador local. Cada entrada valida y prepara todos sus documentos antes de publicar con PostgreSQL y Qdrant. El vault, cada idioma de Wikipedia y el código conservan generaciones independientes.

## Entradas verificadas

| Fuente | Revisión y procedencia |
| --- | --- |
| Wikipedia en español | «PostgreSQL», página 39325, revisión 163987967. La API y su copia local entregaron el mismo wikitext fijado de 25 320 bytes. [Revisión](https://es.wikipedia.org/w/index.php?oldid=163987967) |
| Wikipedia en inglés | «Information retrieval», página 15271, revisión 1265468342. La API y su copia local entregaron el mismo wikitext fijado de 29 168 bytes. [Revisión](https://en.wikipedia.org/w/index.php?oldid=1265468342) |
| `ricardogr07/theguildit-repos` | Commit local y público `03f06ccc247db55cd1e7e38236fdc47b8ae0c650`. El manifiesto incluye 54 archivos regulares permitidos y 54 documentos. El manifiesto fue idéntico ejecutando la CLI desde la raíz y desde el directorio del proyecto. La API pública de GitHub devolvió el mismo blob `2bdae82595ce72fc34c6f89941f6b1c347aeac1d` para `server.py`. [Blob citado](https://github.com/ricardogr07/theguildit-repos/blob/03f06ccc247db55cd1e7e38236fdc47b8ae0c650/projects/mcp-vault-search/src/mcp_vault_search/server.py) |

Wikipedia verifica identidad y huellas antes de extraer texto con `mwparserfromhell` 0.7.2. Las notas indican la revisión, el historial, CC BY-SA 4.0 y la transformación aplicada. Los intervalos del manifiesto corresponden al texto extraído. El código se obtiene de blobs Git sin leer las ediciones del checkout. Sus notas usan el prefijo `codigo/theguildit-repos/` y enlazan la licencia MIT y las líneas del archivo en el SHA exacto.

Las partes se dividen entre líneas y reservan espacio para la atribución dentro del límite de `read_note` de 20 000 caracteres. Una línea que por sí sola excede el límite produce un error antes de que el lote se publique.

## Validación local del 30 de noviembre de 2026

Implementación técnica en `bc16cf6`, sobre C2 `4927a1d`. Windows, Python 3.11.14, PostgreSQL 16.14 y Qdrant 1.20.1.

| Check | Resultado |
| --- | --- |
| Wikipedia por API y offline | El adaptador descargó y validó las dos revisiones fijadas. También leyó las dos copias locales con el mismo control de SHA-1 y SHA-256. |
| Importación con MiniLM en CPU offline | Vault, 12 notas y 22 fragmentos. Wikipedia en español, 1 nota y 39 fragmentos. Wikipedia en inglés, 1 nota y 37 fragmentos. Código, 54 notas y 1083 fragmentos. |
| Reingesta del mismo SHA | Misma generación `8938cd308ef1d596cad42e9583248c39d6b214c0cc7ec965858b4ea370e38828`, 1083 fragmentos reutilizados, 0 embeddings nuevos y ninguna activación nueva. Manifiesto canónico `b48242fa6c88cdd47cd41de20ebd184f32ed5feb90c11716d4467746708fff67`. |
| Citas en MCP | El ejecutable instalado leyó las dos notas atribuidas y el archivo de código en la misma sesión que el vault. La búsqueda literal `def configured_root` devolvió la línea 26 de `server.py`. [Cita GitHub exacta](https://github.com/ricardogr07/theguildit-repos/blob/03f06ccc247db55cd1e7e38236fdc47b8ae0c650/projects/mcp-vault-search/src/mcp_vault_search/server.py#L26) |
| Integración contra ambas bases | 13 pruebas aprobadas. Incluye una actualización de español que conserva inglés, código y vault, y un cambio de código que conserva las otras tres fuentes. |
| Regresión Docker en modo archivos | Se reconstruyó y verificó la imagen CPU. Pasaron las tres herramientas MCP por stdio sin red. Imagen `sha256:cf1b1e089fed2204841a2596fcb38b7e520ac419978f25c3b2d345b078e0b228`. |
| Suite habitual | 168 pruebas aprobadas con extras. En el entorno base, 137 aprobadas y 31 omitidas por sus extras. El manifiesto Git funciona sin extras y la CLI diagnostica si falta el parser de Wikipedia. `uv build --offline` produjo el wheel y la distribución fuente. |

El check inicial de QA falló hasta incorporar `import_snapshot`. QA comprobó con las dos bases y el ejecutable MCP instalado las altas, ediciones y bajas entre dos commits de prueba, un fallo antes de activar, huellas inválidas, reintentos y el vínculo exacto al final de la segunda parte. La revisión crítica detectó el prefijo ausente del código, el mapa ausente de partes de Wikipedia y el error del parser opcional. Se corrigieron esos puntos y se añadió una prueba para la independencia del manifiesto respecto al subdirectorio usado.

## Repetir

Desde `projects/mcp-vault-search`, preparar las bases y sus endpoints con un proyecto descartable según la [guía de C1](C1-evidencia.md#repetir-desde-un-proyecto-compose-limpio). Para C3, instalar además el extra `wikipedia`.

```powershell
uv sync --locked --python 3.11 --extra storage --extra semantic --extra wikipedia
$sha = '03f06ccc247db55cd1e7e38236fdc47b8ae0c650'

uv run --no-sync python -m mcp_vault_search.ingest vault examples/vault
uv run --no-sync python -m mcp_vault_search.ingest wikipedia --language es
uv run --no-sync python -m mcp_vault_search.ingest wikipedia --language en
uv run --no-sync python -m mcp_vault_search.ingest codebase ../.. --sha $sha
uv run --no-sync python -m scripts.verify_source_mcp --sha $sha
uv run --no-sync python -m unittest discover -s tests/integration -v
```

Para importar Wikipedia sin red, pasar `--snapshot` con la respuesta JSON de MediaWiki para la revisión fijada, en `formatversion=2` y con el contenido del slot `main`. Las copias para esta corrida se descargaron en un directorio local ignorado. Con MiniLM en caché, las variables `HF_HUB_OFFLINE=1` y `TRANSFORMERS_OFFLINE=1` permiten repetir la etapa de embeddings sin acceder al Hub.

```powershell
uv run --no-sync python -m mcp_vault_search.ingest codebase ../.. --sha $sha --manifest-only
```

El comando de manifiesto trabaja con objetos Git locales y emite JSON ordenado con blob, SHA-256, licencia y rangos por parte. El recibo de la importación identifica el SHA publicado y el SHA-256 de la representación canónica compacta del manifiesto. [Verificador de citas por MCP](../../scripts/verify_source_mcp.py)
