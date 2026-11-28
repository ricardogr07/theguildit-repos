# Variante CPU de la imagen Docker

La imagen inicial de la etapa 1 instala PyTorch desde el lockfile universal. Para Linux, ese conjunto incorpora bibliotecas CUDA y Triton. El servidor solicita explícitamente inferencia en CPU. Esta variante instala el wheel oficial `torch 2.14.1+cpu` para CPython 3.11 y Linux amd64 y conserva las versiones restantes del lockfile.

## Construir y comprobar

Desde `projects/mcp-vault-search`, con uv 0.10.4 y Docker en modo Linux.

```powershell
python scripts/export_cpu_requirements.py
docker build --pull --platform linux/amd64 --file Dockerfile.cpu --tag mcp-vault-search:parte-3-cpu .
python scripts/verify_docker_image.py --cpu --image mcp-vault-search:parte-3-cpu --output docker-cpu-local.json
```

El exportador usa `uv export --locked`, conserva los hashes de los paquetes y sustituye el artefacto de PyTorch por una URL CPU con SHA-256 fijado. Omite las distribuciones CUDA y Triton del perfil Docker. `uv.lock`, `pyproject.toml` y los módulos del servidor conservan el contenido de la etapa 1.

`Dockerfile.cpu` comprueba que el perfil generado corresponde a la huella del lockfile. La instalación utiliza `uv pip sync --require-hashes` y el build ejecuta `uv pip check` después de instalar el paquete de aplicación. Actualizar el lockfile requiere regenerar el perfil. Actualizar la versión pública de PyTorch requiere revisar también el wheel CPU y su hash en el exportador.

El verificador exige `torch 2.14.1+cpu`, ausencia de soporte CUDA en esa compilación y ausencia de paquetes CUDA y Triton. Comprueba las versiones restantes frente al lockfile, además de las importaciones, el tensor CPU, las huellas de código y los permisos que se validaron en la etapa 1.

El perfil está definido para Linux amd64 y Python 3.11. La imagen original permanece disponible para comparar. Los pesos del modelo se almacenan fuera de ambas imágenes.

## Evidencia

| Imagen | Tamaño informado por Docker |
| --- | --- |
| `mcp-vault-search:parte-3` | 3,163,741,370 bytes |
| `mcp-vault-search:parte-3-cpu` | 344,555,699 bytes |

La reducción medida es de 89.11 %. Se retiran diecinueve distribuciones relacionadas con CUDA y Triton. Las versiones restantes coinciden con las de la imagen inicial. La comprobación de dependencias del build pasó para los 63 paquetes instalados.

- [Verificación de la imagen CPU](docker-cpu-validation.json).
- [Comparación de tamaño y resultados](docker-cpu-comparison.json).
- [Evaluación con el modelo fijado](evaluate-semantic-cpu.json).

La prueba de regresión ejecutó la misma suite de 34 casos, con 33 aprobados y una omisión específica de Windows. La evaluación real usa la revisión `e8f8c211226b894fcb81acc59f3b34ba3efd5f42` del modelo y el corpus del checkpoint de la parte 2. Conserva 2/4 y el orden completo de las notas de las cuatro consultas, con 22 fragmentos y un máximo de 121 tokens.

El primer montaje de la caché de Windows en Linux no permitió resolver los enlaces de los pesos. La caché sí contenía el modelo completo. Se preparó una copia temporal del snapshot con archivos regulares y se comprobó el SHA-256 de los 470,641,600 bytes de `model.safetensors`. La evaluación final funcionó sin red con esa copia montada en solo lectura.

Las huellas de los módulos instalados coinciden entre las dos imágenes. Al contrastar el JSON histórico de la parte 2 aparecen diferencias en las huellas físicas de dos archivos de código y las doce notas. Se comprobó que cada diferencia corresponde a los finales de línea LF y CRLF. El reporte de comparación conserva ese detalle.

Los tamaños se comparan mediante el campo `Size` de Docker. El espacio total del motor también incluye imágenes de comparación, cachés de build y pesos del modelo.

Fuente del artefacto CPU y su hash. [Índice oficial de PyTorch](https://download.pytorch.org/whl/cpu/torch/).
