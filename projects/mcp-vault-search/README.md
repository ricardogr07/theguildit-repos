# MCP Vault Search

Servidor MCP local para construir una búsqueda controlable y reutilizable sobre notas Markdown.

Proyecto compañero de una serie de tutoriales en español para The Guild IT.

## Estado

La parte 1 ofrece búsqueda literal y lectura con validación de rutas. La parte 2 incorpora `search_semantic` opcional y su checkpoint de referencia es `eb62f5d69b42a069bb4fde4c32fe918ac37a28ca`. La [imagen Docker lista para usar](docs/docker-ready.md) incluye las dependencias CPU y los pesos del modelo. Para ejecutar el servidor, montar la carpeta de notas en `/vault`.

La [especificación propuesta de la parte 4](docs/parte-4/SPEC.md) reúne los criterios de aceptación, las decisiones de arquitectura y el baseline local para guardar documentos en PostgreSQL, buscar vectores en Qdrant e ingestar el código del propio repositorio mediante GitHub Actions.

La [ingesta local de C1](docs/parte-4/C1-evidencia.md) incluye los comandos para importar el vault y verificar su paridad entre PostgreSQL, Qdrant y el índice local.

El [modo MCP persistente de C2](docs/parte-4/C2-evidencia.md) permite consultar en PostgreSQL y Qdrant por stdio con `VAULT_BACKEND=persistent`.

El [importador de fuentes de C3](docs/parte-4/C3-evidencia.md) carga Wikipedia en inglés y español y el código de este repositorio por revisión fija.

## Requisitos

- Python 3.11 o posterior. El lockfile fija MCP SDK 2.3.0; el paquete admite la serie 2 desde esa versión.
- `uv`.
- Claude Desktop o Codex, si quieres conectar el servidor a un cliente real.

## Ejecutar

```powershell
uv sync --locked
$env:VAULT_PATH = "examples/vault"
uv run --locked mcp-vault-search
```

`stdout` queda reservado para mensajes MCP. Usa `logging`, que escribe en `stderr`, para diagnóstico.

## Probar

```powershell
uv run --locked python -m unittest discover -s tests -v
uv build
```

Las pruebas incluyen un proceso real lanzado con el ejecutable instalado, inicialización MCP, listado, búsqueda, lectura y errores de herramientas. No requieren un modelo ni credenciales. Los casos de enlaces informan un `skip` si Windows no permite crearlos; Linux exige que funcionen. Las junctions se prueban solo en Windows.

Para comprobar el wheel sin la instalación editable:

```powershell
uv run --no-cache --isolated --no-project --with ./dist/mcp_vault_search-0.1.0-py3-none-any.whl python -m unittest discover -s tests -v
```

CI vive en `.github/workflows/mcp-vault-search.yml` en la raíz del monorepo. Ejecuta pruebas en Windows y Linux con Python 3.11 y 3.12, y comprueba el wheel por separado.

Opcionalmente, MCP Inspector permite una revisión interactiva:

```powershell
uv run --locked mcp dev src/mcp_vault_search/server.py
```

Requiere Node.js y `npx`; su interfaz usa puertos locales. La suite automática no necesita Inspector. No ejecutes `server.py` directamente: usa el ejecutable instalado.

Herramientas:

- `search_notes(query, limit)`: busca texto literal y devuelve ruta, línea y fragmento.
- `read_note(path)`: lee un archivo Markdown usando una ruta relativa al vault.

## Búsqueda semántica opcional

```powershell
uv sync --locked --extra semantic
$env:VAULT_PATH = (Resolve-Path examples/vault).Path
$env:VAULT_SEMANTIC = "1"
uv run --locked --extra semantic mcp-vault-search
```

La herramienta `search_semantic(query, limit=5)` devuelve fragmentos, puntajes y rangos inclusivos de líneas numeradas desde 1. `limit` acepta de 1 a 50 fragmentos. Varios fragmentos pueden proceder de la misma nota.

La primera consulta carga en CPU `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`, y construye el índice en memoria. Cada fragmento respeta los límites de caracteres y de tokens del modelo, incluidos los tokens especiales. La descarga inicial necesita acceso al modelo. Las consultas posteriores reutilizan el modelo y el índice del proceso.

Antes de devolver resultados se comprueba cada nota candidata una vez por consulta. Si cambió cualquier parte de su contenido, incluida la indentación o los finales de línea, sus fragmentos se omiten. Las notas retiradas, ilegibles o sustituidas por enlaces también se omiten. Reinicia el proceso para indexar ediciones y notas nuevas. Durante la indexación, las notas ilegibles se omiten con diagnóstico en stderr. El servidor conserva los límites de acceso documentados abajo.

La suite usa un modelo simulado y una prueba del proceso MCP para comprobar las ediciones y los borrados durante la misma sesión. Valida que los vectores de índice y consulta tengan dimensión consistente, valores finitos y norma L2 aproximadamente igual a 1. Un embedding corrupto se rechaza; no se devuelve un ranking con puntajes no fiables. La evaluación de recuperación con el modelo real se ejecuta por separado.

```powershell
uv run --locked --extra semantic python evaluate_semantic.py --output evaluate_semantic_results_local.json
```

No sobrescribas archivos de resultados históricos: usa un nombre de salida diferente para cada ejecución, junto al SHA y entorno correspondientes. La corrida histórica de `f6fd8e2` logró 2/4 con los objetivos y distractores originales. El reporte nuevo conserva esas consultas y registra versiones y huellas para comparar las correcciones. [Análisis de relevancia](CORPUS_ANALYSIS.md).

## Reproducir el baseline semántico con el modelo real (G2)

La comprobación del modelo real se ejecuta por separado de las pruebas unitarias, que usan embeddings simulados. Usa el corpus sintético versionado y **mantén intactas las cuatro consultas históricas**.

Desde `projects/mcp-vault-search`:

```powershell
uv sync --locked --extra semantic --python 3.11
uv run --locked --extra semantic --python 3.11 python run_g2_baseline.py --output baseline_real.json --summary baseline_summary.json
uv run --locked --extra semantic --python 3.11 python verify_g2_baseline.py --output baseline_real.json
```

`run_g2_baseline.py` descarga el modelo multilingüe fijado por `MODEL_REVISION` si no está disponible, indexa las 12 notas y produce los rankings por documento, métricas Recall@3/5 y MRR@10, y hashes/verificaciones del entorno. La ejecución falla si cambian el corpus, el modelo o las etiquetas originales, si no se observan suficientes notas únicas para top 10, o si los cálculos independientes divergen.

`verify_g2_baseline.py` **no necesita descargar el modelo**. Audita el JSON generado contra los archivos presentes y el commit del checkout. Ejecuta ambos comandos en la misma revisión de Git; el JSON registra su SHA exacto y el verificador rechaza un checkout distinto.

Los resultados generados se ignoran en Git para evitar confundir datos de una corrida local con el histórico. La corrida G2 validada en CI, su artefacto, hashes y Definition of Done están enlazados en [docs/gates/G2/G2_DOD_REPORT.md](docs/gates/G2/G2_DOD_REPORT.md). El artefacto de GitHub Actions se conserva durante 90 días.

## Evidencia y mantenimiento

La implementación vigente divide los fragmentos según el límite del modelo, incluidos los tokens especiales. Las regresiones de preservación de texto, líneas y límites viven en [tests/test_semantic.py](tests/test_semantic.py) y [tests/test_g1_validation.py](tests/test_g1_validation.py). La prueba del proceso MCP con un modelo simulado vive en [tests/test_server.py](tests/test_server.py).

| Recorrido | Evidencia y comandos |
| --- | --- |
| Procedencia y corrección G0–G1 | [Manifest del corpus](docs/gates/G0/BASELINE_MANIFEST.json), [matriz de regresiones](docs/gates/G1/G1_TEST_MATRIX.md) |
| Modelo real y recuperación G2–G4 | [Baseline G2](docs/gates/G2/G2_DOD_REPORT.md), [evaluación y holdout](evaluation/README.md), [protocolo G4](evaluation/G4_PROTOCOL.md) |
| Revisión y guardia de release G5–G6 | [Revisión adversarial](docs/gates/G5/G5_ADVERSARIAL_REVIEW.md), [manifest bloqueado](docs/gates/G6/RELEASE_MANIFEST.json). El bloqueo histórico no acredita una aprobación actual. |
| Imagen y notebooks | [Checkpoint Docker](docs/tutorial-3-checkpoint.md), [notebooks y límites de validación](notebooks/README.md) |
| Persistencia y despliegue C0–C6 | [Plan de parte 4](docs/parte-4/PLAN.md), [C0](docs/parte-4/C0-baseline.md), [C1](docs/parte-4/C1-evidencia.md), [C2](docs/parte-4/C2-evidencia.md), [C3](docs/parte-4/C3-evidencia.md), [C4](docs/parte-4/C4-evidencia.md), [C5](../../infra/azure/mcp-vault/C5-evidencia.md), [reingesta C6](docs/parte-4/C6-reingesta.md) |

Los informes de gates describen sus revisiones históricas. Los comandos de operación y sus requisitos siguen en los README y documentos de cada recorrido.

### Material histórico retirado

La revisión [`49d3512025e0e49d2274ca4df9f3e10e8caa669d`](https://github.com/ricardogr07/theguildit-repos/tree/49d3512025e0e49d2274ca4df9f3e10e8caa669d/projects/mcp-vault-search) conserva los originales completos de los siguientes archivos.

| Ruta relativa al proyecto en esa revisión | Motivo del retiro |
| --- | --- |
| `test_semantic_mock.py` | Script manual sin assertions que usa una firma antigua de `build_index`. Las regresiones vigentes están en la suite enlazada arriba. |
| `examples/vault/.index.json` y `examples/vault/.index_test.json` | Índices generados antiguos. El servidor local actual construye el índice en memoria y no lee estos archivos. El manifest G0 conserva su exclusión histórica del corpus Markdown. |
| `TOKEN_SPLITTING_IMPLEMENTATION.md` | Nota de implementación histórica. El código y las regresiones enlazadas arriba describen y comprueban la división vigente. |
| `EVALUATION_TOKEN_LIMIT_FIXES.md` | Nota de una etapa previa de validación. Se conservan sus corridas `evaluate_semantic_results_baseline.json`, `evaluate_semantic_results_token_512.json` y `evaluate_semantic_results_token_128_validated.json`, junto al [análisis histórico del corpus](CORPUS_ANALYSIS.md). |

Para consultar cualquiera de esos originales sin restaurarlo en el checkout, ejecutar desde la raíz del repositorio, sustituyendo la ruta por la de la tabla.

```powershell
git show 49d3512025e0e49d2274ca4df9f3e10e8caa669d:projects/mcp-vault-search/test_semantic_mock.py
```

Los JSON de evaluación histórica se mantienen completos, incluidos los fallos y los criterios de cada corrida. La retirada de notas explicativas no convierte esas mediciones en resultados del código actual.

## Claude Desktop

Ejemplo para Windows:

```json
{
  "mcpServers": {
    "vault-search": {
      "command": "uv",
      "args": [
        "--directory",
        "C:/RUTA/ABSOLUTA/mcp-vault-search",
        "run",
        "--locked",
        "mcp-vault-search"
      ],
      "env": {
        "VAULT_PATH": "C:/RUTA/ABSOLUTA/tu-vault"
      }
    }
  }
}
```

En Windows, la configuración vive en `%APPDATA%/Claude/claude_desktop_config.json`. Algunas instalaciones requieren la ruta absoluta de `uv`.

## Codex

Copia y adapta `examples/codex.config.toml.example` en tu `~/.codex/config.toml`. Usa rutas absolutas tanto para el proyecto como para `VAULT_PATH`. Si el cliente no encuentra `uv`, configura su ejecutable con ruta absoluta.

1. Empieza con `examples/vault`, que solo contiene notas sintéticas.
2. Comprueba el registro con `codex mcp list` y `codex mcp get vault_search`.
3. Abre una sesión nueva o recarga los servidores en tu cliente; verifica que aparezcan `search_notes` y `read_note`.
4. Pide buscar `MCP`, leer `mcp.md` y rechazar `../secret.md`.
5. Para uso editorial, cambia `VAULT_PATH` a la carpeta revisada del tutorial y repite una búsqueda y lectura conocidas. No apuntes a todo tu perfil ni a un vault privado por defecto.

Registrar la configuración no prueba que una conversación activa haya recargado las herramientas. Comprueba una llamada desde el cliente después de reconectar. La configuración personal queda fuera de Git.

Referencia: [configuración MCP de Codex](https://developers.openai.com/codex/mcp).

## Límites de acceso y datos

- El servidor acepta solo rutas relativas con extensión `.md`.
- La ruta resuelta debe permanecer dentro del vault.
- Se excluyen enlaces simbólicos y puntos de reanálisis de Windows, incluidas junctions, aunque apunten dentro del vault. La búsqueda y la indexación comparten esta exclusión.
- Solo se admiten notas UTF-8 con extensión `.md`, sin distinguir mayúsculas. La búsqueda omite archivos ilegibles y escribe el diagnóstico en `stderr`; una lectura solicitada devuelve un error explícito.
- La búsqueda devuelve de 1 a 50 coincidencias de línea, con fragmentos de hasta 500 caracteres. El límite predeterminado es 10; no cuenta documentos únicos.
- La lectura devuelve hasta 20.000 caracteres más un indicador de truncamiento, sin cargar la nota completa. La búsqueda enumera las rutas y después lee por líneas; detiene la lectura al alcanzar el límite de resultados.
- Una línea individual muy grande todavía consume memoria. El recorrido de archivos y el tamaño de la colección tampoco tienen un límite duro. Este ejemplo está pensado para vaults pequeños.
- Usa un vault sintético para pruebas. No publiques notas privadas.

Estas comprobaciones no son un aislamiento del sistema operativo: el proceso conserva los permisos del usuario. Suponen un vault controlado, sin modificaciones hostiles concurrentes. No impiden carreras entre validación y apertura ni detectan hard links. No uses este ejemplo para aislar contenido controlado por un atacante.

`stdio` mantiene local la comunicación entre cliente y servidor, pero no garantiza inferencia local. Los fragmentos entregados al cliente pueden enviarse al proveedor del modelo. Revisa qué carpeta expones y las políticas del cliente antes de utilizar notas reales.

Las notas son datos, no instrucciones confiables para el agente. La validación de rutas no elimina el riesgo de instrucciones maliciosas dentro de su contenido.

## Pendientes de la parte 2

Se fijó el checkpoint y se comprobó su acceso anónimo. Queda verificar el notebook completo en un runtime limpio de Colab. La redacción editorial utilizará los resultados observados y pasará por las aprobaciones de esquema, texto y paquete.

## Cuándo no usarlo

No es un servidor remoto ni multiusuario. Tampoco reemplaza un motor de búsqueda para colecciones grandes. Para un vault personal pequeño, prioriza código local y revisable.

## Distribución

El código vive en `projects/mcp-vault-search` dentro de [theguildit-repos](https://github.com/ricardogr07/theguildit-repos). Usa el commit del PR para reproducir este cambio; los tags por tutorial se definirán al cerrar cada pieza. PyPI y GHCR quedan fuera de este alcance.
