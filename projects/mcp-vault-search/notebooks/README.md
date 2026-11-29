# Notebooks del servidor MCP

## Parte 3 · Imagen Docker con modelo incluido

[`docker_checkpoint.ipynb`](docker_checkpoint.ipynb) construye y prueba la imagen real del checkpoint `3e50b1176ee5cfe2aad14a6886385aaeeaeb2ab3`. Conserva el modelo y el corpus; la ejecución no modifica el servidor.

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

Todas las celdas de código se ejecutaron de forma secuencial en un host Windows con Docker Linux amd64. [Registro local](../docs/docker-notebook-local-validation.json). No es una ejecución desde la interfaz de Colab ni desde una T4 administrada. Ese paso sigue pendiente y debe registrarse por separado.

El notebook conserva un enlace al baseline 2/4, pero no vuelve a ejecutar las cuatro consultas de evaluación. Comprueba el empaquetado y el recorrido MCP real. El ZIP no incluye credenciales ni notas personales. El servidor no se expone como servicio remoto para Claude Code: el cliente de prueba es el SDK dentro del runtime.

## Parte 2 · Experimento semántico

El recorrido semántico de Colab de la parte 2 tiene su entrega en la rama `codex/mcp-vault-colab`. No debe confundirse con esta comprobación Docker: puede experimentar con el modelo sin requerir un daemon Docker.

En Jupyter, la descarga del ZIP incluye sus bytes en un enlace de datos; no depende de que el servidor pueda servir la carpeta temporal. En Colab se conserva `files.download` cuando está disponible. La comprobación local del enlace verifica que su payload reconstruye el ZIP original.
