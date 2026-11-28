# Docker listo para usar

La imagen `mcp-vault-search:ready` incluye el servidor, PyTorch CPU y los pesos del modelo multilingüe fijados a la revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. La búsqueda semántica está activada. El único montaje necesario es una carpeta de notas Markdown legibles en UTF-8.

## Construir una vez

Desde `projects/mcp-vault-search`, con Docker ejecutando contenedores Linux amd64.

```powershell
docker build --pull --platform linux/amd64 --tag mcp-vault-search:ready .
```

Las dependencias y el modelo se descargan durante la construcción. La imagen conserva la ficha y la licencia Apache 2.0 del modelo. El manifiesto `/opt/huggingface/model-manifest.json` registra la revisión y las huellas de los archivos incluidos.

Para construir la variante compacta con pesos externos, seleccionar `--target runtime` y la etiqueta `mcp-vault-search:parte-3-cpu`. La variante `ready` es la opción de este recorrido para usar las herramientas directamente.

## Conectar la carpeta de notas

Este comando usa el vault sintético del proyecto. Para usar otra carpeta, cambiar únicamente la ruta que resuelve `$notes`.

```powershell
$notes = (Resolve-Path examples/vault).Path
docker run --rm -i --network none --mount "type=bind,src=$notes,dst=/vault,readonly" mcp-vault-search:ready
```

El proceso espera mensajes MCP por entrada estándar. Un cliente MCP compatible inicia ese mismo comando y realiza las llamadas. Los valores predeterminados dentro de la imagen son `/vault`, semántica activada, dos hilos de cómputo y uso offline del modelo incluido.

## Codex CLI

Copiar el bloque de `examples/codex.docker.config.toml.example` a `~/.codex/config.toml` y sustituir `C:/RUTA/NOTAS` por la ruta absoluta del vault. Docker debe estar disponible en el PATH del cliente y la imagen debe existir localmente.

```toml
[mcp_servers.vault_docker_demo]
command = "docker"
args = ["run", "--rm", "-i", "--network", "none", "--mount", "type=bind,src=C:/RUTA/NOTAS,dst=/vault,readonly", "mcp-vault-search:ready"]
tool_timeout_sec = 300
```

Abrir una sesión nueva y dirigir las llamadas a `vault_docker_demo`. Las tres herramientas son `search_notes`, `search_semantic` y `read_note`. La primera búsqueda semántica carga el modelo y construye el índice en memoria con las notas montadas. Un proceso nuevo reconstruye ese índice.

## Repetir las comprobaciones de desarrollo

```powershell
python scripts/verify_docker_image.py --cpu --bundled-model --image mcp-vault-search:ready --output docker-ready-local.json
uv run --locked python scripts/verify_docker_mcp.py --image mcp-vault-search:ready --output docker-ready-mcp-local.json
```

El primer comando comprueba la imagen, sus paquetes, las huellas del modelo y sus permisos. El segundo abre sesiones MCP nuevas con Docker y `--network none`. Monta solo una copia temporal del vault, comprueba las tres herramientas, edita y retira notas desde el host y vuelve a iniciar el servidor para verificar la reconstrucción. También comprueba el rechazo de una ruta externa y de escritura en el montaje.

El reporte guarda los tiempos observados de la primera búsqueda y de una consulta posterior. Esas mediciones corresponden a este equipo y al estado de su caché de sistema de archivos.

La comprobación del 2026-11-28 ejecutó las tres herramientas con el modelo real, sin red y sin montar una caché externa. La primera búsqueda semántica tardó 25.69 segundos y una consulta posterior 0.07 segundos en este equipo. El vault permaneció en solo lectura dentro del contenedor. Las ediciones y el borrado se hicieron desde el host sobre una copia temporal y sus resultados se comprobaron antes y después de reiniciar.

La suite original ejecutó 34 pruebas, con 33 aprobadas y una omitida por ser específica de Windows. La evaluación de las cuatro consultas conservó el 2/4 y el orden completo de las notas. La imagen informa 782,784,643 bytes mediante el campo `Size` de Docker.

[Verificación de la imagen](docker-ready-validation.json) · [Recorrido MCP](docker-ready-mcp.json) · [Evaluación](evaluate-semantic-ready.json) · [Resumen de entrega](docker-ready-summary.json)

## Compartir una imagen ya construida

```powershell
docker save --output mcp-vault-search-ready.tar mcp-vault-search:ready
```

En el equipo receptor, con Docker instalado, cargar el archivo y configurar la carpeta de notas.

```powershell
docker load --input mcp-vault-search-ready.tar
```

La publicación en un registro de imágenes corresponde a la entrega posterior del checkpoint. El archivo transferido incluye el modelo y las dependencias. Las notas permanecen en la carpeta que el receptor monta al ejecutar el contenedor.
