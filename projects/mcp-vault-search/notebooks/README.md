# Notebooks del servidor MCP

## Parte 3 · Imagen Docker con modelo incluido

[`docker_checkpoint.ipynb`](docker_checkpoint.ipynb) construye y prueba la imagen real del checkpoint `618f86cf94a3f966e44b3105d50a858a1f0f657b`. Conserva el modelo y el corpus; la ejecución no modifica el servidor.

Requisitos: un runtime propio con Python 3.11 o posterior, Git y Docker Linux amd64. El daemon debe poder montar las rutas del runtime. Se puede abrir desde Jupyter o VS Code, o conectar ese runtime a la interfaz de Colab siguiendo su [guía oficial](https://research.google.com/colaboratory/local-runtimes.html), opción Jupyter. Para una VM propia remota, la guía documenta el reenvío de puerto mediante SSH.

Una GPU T4 asignada por Colab no proporciona por sí misma Docker. Este notebook se detiene si no encuentra un daemon accesible. No instala Docker dentro de una VM administrada, no modifica sus privilegios y no crea recursos de nube. La imagen usa PyTorch CPU; no necesita GPU ni aprovecha una T4.

### Recorrido

1. Comprueba Docker y la plataforma.
2. Clona el repositorio público en una carpeta temporal y fija el hash.
3. Construye la imagen con pesos incluidos.
4. Prepara un SDK MCP cliente aislado.
5. Verifica hashes, dependencias y ejecución offline.
6. Prueba las tres herramientas con una copia temporal del vault; edita, elimina y reinicia.
7. Exporta los reportes a un ZIP.

Las dependencias de inferencia se fijan y comprueban dentro de la imagen. En el entorno cliente se fija `mcp==2.3.0`; sus dependencias transitivas no constituyen otro entorno de inferencia.

### Validación y límites

Todas las celdas de código se ejecutaron de forma secuencial en un host Windows con Docker Linux amd64. [Registro del checkpoint integrado](../docs/docker-notebook-integrated-validation.json). El [registro anterior](../docs/docker-notebook-local-validation.json) conserva su ejecución del checkpoint histórico. No es una ejecución desde la interfaz de Colab ni desde una T4 administrada. Ese paso sigue pendiente y debe registrarse por separado.

El notebook conserva un enlace al baseline 2/4, pero no vuelve a ejecutar las cuatro consultas de evaluación. Comprueba el empaquetado y el recorrido MCP real. El ZIP no incluye credenciales ni notas personales. El servidor no se expone como servicio remoto para Claude Code: el cliente de prueba es el SDK dentro del runtime.

En Jupyter, la descarga del ZIP incluye sus bytes en un enlace de datos; no depende de que el servidor pueda servir la carpeta temporal. En Colab se conserva `files.download` cuando está disponible. La comprobación local del enlace verifica que su payload reconstruye el ZIP original.

## Parte 2 · Experimento semántico

El experimento semántico puede ejecutarse sin un daemon Docker. El notebook conserva su checkpoint histórico, separado de la comprobación Docker.

[Abrir el notebook en Colab](https://colab.research.google.com/github/ricardogr07/theguildit-repos/blob/tutorial-3/projects/mcp-vault-search/notebooks/semantic_search.ipynb)

El notebook descarga el código y las doce notas sintéticas del commit `eb62f5d69b42a069bb4fde4c32fe918ac37a28ca`. Utiliza el evaluador de ese checkout y el modelo multilingüe de revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`.

## Ejecutar

1. Abrir el enlace de Colab e iniciar sesión si el servicio lo solicita.
2. Seleccionar un runtime nuevo con CPU.
3. Ejecutar las celdas en orden desde el principio. La instalación prepara Python 3.11 y un entorno del proyecto mediante `uv==0.10.4` y `uv sync --locked --extra semantic`.
4. Revisar las cuatro consultas y la tabla que compara las posiciones actuales con la corrida de referencia.
5. Descargar `evaluate_semantic_results_colab.json` desde la carpeta temporal mostrada por el notebook.

La primera instalación necesita acceso a GitHub, PyPI y los pesos del modelo. El lockfile de Linux incluye bibliotecas CUDA aunque la inferencia se ejecute en CPU. La descarga puede ser grande. Las ejecuciones posteriores pueden reutilizar la caché del runtime.

## Qué comprobar

- El commit descargado debe ser exactamente `eb62f5d69b42a069bb4fde4c32fe918ac37a28ca`.
- El corpus contiene doce notas y el reporte registra la revisión fija del modelo.
- El máximo de tokens de los fragmentos debe respetar el límite de 128, incluidos los tokens especiales.
- La tabla conserva las cuatro consultas, los objetivos y los distractores originales, incluidos los fallos. La corrida de referencia incluida en el checkpoint logró 2/4.
- El fragmento inspeccionado debe encontrarse dentro de las líneas indicadas de la nota original.
- Las huellas del reporte deben coincidir con los archivos usados en la ejecución. Los finales de línea de un checkout en Windows pueden dar huellas distintas de las de Linux.

## Estado de verificación

El 2026-11-10 se publicó la rama del checkpoint. Se comprobó sin credenciales el acceso HTTP 200 al commit y a diecisiete archivos, incluidos el código, el lockfile y las doce notas. Los archivos descargados coinciden con los objetos Git del commit.

El notebook pasó la validación de formato y se ejecutaron sus siete celdas completas en un kernel temporal de Jupyter en Windows. Esa prueba descargó un checkout nuevo del commit público, preparó su entorno con el lockfile y utilizó los pesos fijados disponibles en caché. Se observaron 2/4 consultas aprobadas, 22 fragmentos y un máximo de 121 tokens. Las comprobaciones de líneas y huellas terminaron correctamente.

La ejecución completa en un runtime limpio de Colab queda pendiente de verificación. La vista de Colab disponible en esta sesión solicita iniciar sesión. El notebook utiliza el corpus público y explora indexación y ranking. La conexión MCP al cliente corresponde al recorrido local del tutorial.

