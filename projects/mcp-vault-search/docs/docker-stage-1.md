# Docker · Etapa 1

Este documento conserva la validación histórica del Dockerfile en el commit `9a25e83`. El Dockerfile principal actual construye la [imagen lista para usar](docker-ready.md). La [variante CPU compacta](docker-cpu.md) permite comparar una instalación optimizada con la imagen inicial descrita aquí. Para repetir los comandos históricos de esta etapa, usar su commit correspondiente.

Esta entrega prepara la imagen local del servidor con el extra semántico. Parte del checkpoint `eb62f5d69b42a069bb4fde4c32fe918ac37a28ca`, conserva el código de las herramientas y usa el mismo `uv.lock`.

## Construcción

Desde `projects/mcp-vault-search`, con Docker ejecutando contenedores Linux.

```powershell
docker build --pull --platform linux/amd64 --progress plain --tag mcp-vault-search:parte-3 .
python scripts/verify_docker_image.py --image mcp-vault-search:parte-3 --output docker-stage-1-local.json
```

El verificador requiere Python 3.11 o posterior en el host. Lee el lockfile y contrasta las versiones instaladas. Ejecuta el contenedor sin red, comprueba las importaciones, las huellas de los tres módulos de aplicación, el usuario y los permisos de la caché. Escribe un JSON de evidencia en la ruta elegida.

La imagen base es Python 3.11.14 sobre Debian Bookworm y uv es 0.10.4. Ambos se fijan por digest en el Dockerfile. El primer paso de instalación utiliza `uv sync --locked --extra semantic --no-dev --no-install-project`. El segundo instala el paquete con `--no-editable`. Las bibliotecas de ejecución se seleccionan del lockfile para la plataforma Linux. El backend de construcción Hatchling conserva la restricción del proyecto y se resuelve en el entorno aislado de build de uv.

La fase final copia el entorno instalado. El usuario `app` tiene UID y GID 10001. El código instalado permanece bajo propiedad de root y la caché declarada en `HF_HOME=/home/app/.cache/huggingface` permite escritura al usuario de ejecución. El entrypoint es `mcp-vault-search` y `VAULT_PATH` apunta a `/vault`.

El contexto permite únicamente `pyproject.toml`, `uv.lock`, `README.md` y los módulos Python de `src/mcp_vault_search`. Añadir nuevos recursos del paquete requiere revisar también esa lista. El modelo, las notas, las pruebas y los archivos del host se incorporan en las etapas correspondientes del recorrido.

## Evidencia de esta etapa

El [registro de validación](docker-stage-1-validation.json) incluye identificador y tamaño de imagen, plataforma, versiones, huellas del código y resultado de los permisos. El [registro de construcción](docker-stage-1-builds.json) conserva las duraciones, el resultado de la suite y la comprobación de las capas.

La comprobación local del 2026-11-28 pasó las importaciones sin red, las versiones contra el lockfile, las huellas de los módulos y los permisos del usuario 10001. También pasó una operación pequeña con un tensor en CPU. La imagen informa aproximadamente 3.16 GB mediante el campo `Size` de Docker. Ese valor describe la imagen y debe distinguirse del consumo de disco total del motor y su caché de construcción.

La suite original ejecutada contra el paquete instalado en la imagen corrió 34 pruebas, con 33 aprobadas y una omitida por ser específica de junctions en Windows. Las pruebas del proceso MCP emplean un modelo simulado. Para repetirlas desde PowerShell, montar únicamente la carpeta de pruebas y usar `/tmp` como directorio escribible.

```powershell
$testsPath = (Resolve-Path tests).Path
docker run --rm --network none --workdir /tmp --mount "type=bind,src=$testsPath,dst=/tests,readonly" --entrypoint python mcp-vault-search:parte-3 -m unittest discover -s /tests -v
```

La construcción final con las fuentes normalizadas a los bytes del commit tardó 397.57 segundos con las descargas ya disponibles. La repetición del mismo contexto tardó 1.96 segundos y mostró las dos operaciones `uv sync` como `CACHED`. El ensayo inicial con descargas tardó 687.82 segundos. Ese ensayo tenía la conversión de finales de línea de Windows y precedió al ajuste del README. Su tiempo se conserva como observación del costo inicial, y la imagen final se valida por separado.

También se repitió la construcción desde el worktree limpio del commit `0b4d1561056a289db65d64bc02d6ffe1f8f8be3a`, bajo la etiqueta local `mcp-vault-search:stage-1-clean`. Tardó 0.98 segundos y las capas del sistema de archivos coincidieron con las de la imagen validada `mcp-vault-search:parte-3`.

El lockfile incluye bibliotecas CUDA en Linux aunque el servidor haga inferencia en CPU. La revisión registra su costo en tamaño y descarga antes de decidir si conviene preparar una variante CPU en otra entrega.

La reutilización de capas se comprueba con una segunda construcción del mismo contexto. Los tiempos son observaciones de esta máquina y dependen de caché y red. La fijación de entradas facilita repetir el entorno. Este recorrido compara versiones, código instalado y capas del sistema de archivos entre construcciones.

La próxima etapa valida montajes, descarga del modelo, persistencia de sus pesos y llamadas MCP reales. El JSON de esta etapa verifica la imagen y sus importaciones sin cargar pesos.

Referencia del patrón de instalación y caché de construcción. [Documentación de uv en Docker](https://docs.astral.sh/uv/guides/integration/docker/).
