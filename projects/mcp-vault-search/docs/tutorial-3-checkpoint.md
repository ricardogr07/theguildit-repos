# Parte 3: checkpoint integrado

El tag anotado `tutorial-3` identifica el checkpoint de código integrado en
`master` para preparar el HTML de la parte 3. Reúne las PR #13–18: validación de
embeddings, herramientas de evaluación, guardas de release, imagen Docker CPU
con pesos incluidos y notebook Docker. Los tags `tutorial-1` y `tutorial-2`
conservan sus commits originales.

## Reproducir

```powershell
git fetch origin --tags
git switch --detach tutorial-3
git rev-parse HEAD
cd projects/mcp-vault-search
uv run --locked --python 3.11 python -m unittest discover -s tests -q
docker build --target ready -t mcp-vault-search:tutorial-3 .
uv run --locked --python 3.11 python scripts/verify_docker_image.py --image mcp-vault-search:tutorial-3 --cpu --bundled-model --output image-local.json
uv run --locked --python 3.11 python scripts/verify_docker_mcp.py --image mcp-vault-search:tutorial-3 --output mcp-local.json
```

Para enlaces del tutorial, resolver el tag con `git rev-parse tutorial-3^{commit}`
y usar ese SHA en las URLs de GitHub, raw y Colab. El tag no debe moverse.
El notebook Docker incluido conserva su experimento anterior fijado en
`3e50b1176ee5cfe2aad14a6886385aaeeaeb2ab3`; abrirlo desde este tag no cambia
automáticamente el código que descarga. Los comandos anteriores prueban el
checkpoint integrado.

La versión actual de [`notebooks/docker_checkpoint.ipynb`](../notebooks/docker_checkpoint.ipynb)
ya descarga `618f86cf94a3f966e44b3105d50a858a1f0f657b`, el commit del tag.
Su [ejecución integrada](docker-notebook-integrated-validation.json) se registra
por separado y comprueba también la descarga del ZIP desde Jupyter. El tag
`tutorial-3` permanece intacto; para abrir el notebook actualizado se usa su
propio commit posterior.

## Alcance de la validación

- Suite local: 118 pruebas aprobadas en Windows con Python 3.11.14.
- El corpus y las consultas históricas permanecen intactos. El resultado 2/4
  es el baseline histórico; este checkpoint no declara mejoras de recuperación.
- GitHub Actions se omite por agotamiento de la cuota mensual. No se presenta
  la validación local como una corrida de CI ni como validación en Linux.
- Las anotaciones nuevas de relevancia siguen propuestas. No se ejecuta el
  holdout ni se inventan aprobaciones independientes.

La [evidencia local](tutorial-3-validation.json) registra la imagen de
782.794.208 bytes, sus huellas y el recorrido MCP offline aprobado: búsqueda,
lectura, rechazo de rutas externas, edición, borrado y reconstrucción al reiniciar.
El SHA del candidato probado se conserva en el reporte; los cambios posteriores
solo documentan esa evidencia. No se repitió la evaluación de recuperación.

## Relación con G6

Este tag congela el tutorial Docker y no es `tutorial-2-stable`. La integración
en `master` fue autorizada por Ricardo después de integrar ambos stacks. Las
referencias a la antigua base `codex/mcp-vault-colab` en el plan G6 documentan
el proceso anterior; sus commits permanecen en la historia de este checkpoint.

`python -m scripts.check_release_gate` debe seguir rechazando el manifiesto
propuesto. El release semántico estable necesita todavía sus aprobaciones y
evidencias independientes. Integrar las guardas y crear el tag del tutorial no
cambia esos estados ni habilita un release estable.
