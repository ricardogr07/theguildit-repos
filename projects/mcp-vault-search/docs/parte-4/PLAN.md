# Parte 4 · Plan de implementación y revisión de C0

**Estado.** C0 aprobado con los ajustes de Ricardo. C1 espera el visto bueno para implementar. La [especificación](SPEC.md) define los contratos R1–R6, los [ADR](ADR.md) describen las decisiones propuestas y la [línea base](C0-baseline.md) registra la evidencia disponible.

## Cómo trabajar cada checkpoint

Tomar como base el último checkpoint aprobado. Preparar una rama y commits pequeños por tramo. Si el trabajo sigue local, usar como base el commit revisado del tramo anterior. Los títulos de PR sirven para preparar la revisión cuando se autorice el envío. Cada tramo tiene implementación, QA y crítica independientes. Codex integra, actúa como juez final y revisa el resultado con Ricardo antes del siguiente checkpoint.

Para cada cambio de comportamiento, ejecutar primero la prueba que reproduce el fallo, corregirlo y repetir la prueba más la suite aplicable. El commit debe quedar verde. Al cerrar cada checkpoint guardar la versión de las herramientas, el SHA probado, las imágenes usadas, los comandos, los resultados observados y las limitaciones. Los resultados de una integración local y los de GitHub Actions se registran por separado.

| Tramo | Rama | Título previsto de PR | Responsable del tramo |
| --- | --- | --- | --- |
| C0 · Especificación | `codex/parte-4-c0-arquitectura` | Parte 4 · Especificación, ADR y plan de implementación | Especificación y evidencia |
| C1 · Persistencia | `codex/parte-4-c1-persistencia` | Parte 4 · Ingesta local con PostgreSQL y Qdrant | Almacenamiento e importador |
| C2 · Lectura MCP | `codex/parte-4-c2-mcp` | Parte 4 · Consulta MCP de documentos persistentes | Servidor y contrato MCP |
| C3 · Fuentes reales | `codex/parte-4-c3-fuentes` | Parte 4 · Ingesta de Wikipedia y del propio repositorio | Selección, extracción y procedencia |
| C4 · Compose remoto local | `codex/parte-4-c4-compose` | Parte 4 · Compose reproducible y cliente MCP por HTTPS | Operación y recuperación local |
| C5 · Azure | `codex/parte-4-c5-azure` | Parte 4 · Demo en Azure con Terraform y up/down | Infraestructura y evidencia operativa |
| C6 · Actions | `codex/parte-4-c6-autoingesta` | Parte 4 · Autoingesta del código de theguildit-repos | Workflow y entrega de solicitudes |
| C7 · Editorial | `codex/parte-4-editorial` en `theguildit-content` | Parte 4 · Entrega editorial del recorrido verificado | Manuscrito, evidencia y paquete editorial |

## C0 · Cierre de especificación

**Entregable.** SPEC, ADR, baseline y este plan local. La suite de la parte 3 y el recorrido MCP offline ya tienen evidencia. También están identificadas dos revisiones reales de Wikipedia, una por idioma, y una entrada del propio repositorio. C0 documenta implementaciones propuestas y fija las pruebas que deberán demostrarlas.

**Cierre acordado con Ricardo.** C0 fue aprobado sobre la revisión `84b5072` con los ajustes registrados aquí. El visto bueno para implementar C1 se dará después de revisar el alcance y los checks de la siguiente sección.

- [x] R1–R3 y ADR 02. PostgreSQL para documentos, Qdrant para vectores y activación tras verificar la carga.
- [x] R4 y ADR 04. Vault, Wikipedia en inglés y español por revisión y código de `theguildit-repos` seleccionado por árbol Git.
- [x] R5 y ADR 01/03. Demo MCP para probadores en una VM Linux con Terraform y Compose, comandos `up`/`down` con capacidad de cero o una VM y límites de uso. Talla, presupuesto y umbrales se fijan con las mediciones de C4.
- [x] R6 y ADR 05. Autoingesta del propio repositorio con confirmación por SHA.

## C1 · Persistencia e ingesta local

**Objetivo.** Tras el visto bueno de C1, importar el vault de la parte 3 mediante una CLI local y publicar un snapshot por fuente que pueda sobrevivir a fallos entre servicios. El alcance es almacenamiento e importación. La conexión con el servidor MCP se revisa en C2.

1. `feat(storage): add PostgreSQL schema and local vector store`. Añadir la migración en `sql/`, el extra `storage` con clientes de PostgreSQL y Qdrant en `pyproject.toml` y su lockfile, y `compose.storage.yaml` con imágenes fijadas, volúmenes descartables para pruebas y endpoints de desarrollo limitados a loopback. Comprobar claves, rutas, notas vacías, colección de 384 dimensiones y verificación de migración desde una base vacía.
2. `feat(ingest): stage deterministic vault generations`. Implementar `python -m mcp_vault_search.ingest vault` y reutilizar el fragmentador y el modelo existentes. El manifiesto identifica revisión, ruta, hashes y versiones del procesamiento. Preparar documentos y fragmentos en PostgreSQL y hacer upsert con IDs deterministas en Qdrant. Reutilizar el vector del fragmento activo cuando coincidan texto y configuración. Los errores de archivos y rutas se detectan antes de activar el candidato.
3. `feat(ingest): publish verified generations and recover interrupted imports`. Serializar por fuente con un bloqueo de sesión en PostgreSQL desde la preparación hasta la activación. Cotejar puntos e IDs en Qdrant y hacer que la transacción SQL active solo el candidato esperado. Para la consulta semántica, adquirir un bloqueo compartido de transacción antes de leer los punteros de activación en PostgreSQL con aislamiento `READ COMMITTED` y conservarlo hasta resolver los resultados desde ambos servicios. La activación toma el bloqueo exclusivo solo al cambiar el puntero. Así espera a las consultas que todavía leen la generación anterior sin bloquearlas durante el cálculo de embeddings. La limpieza bajo el bloqueo de la fuente retira únicamente generaciones inactivas verificadas. Limitar la espera de las consultas a Qdrant para acotar el bloqueo de la activación. Probar un corte después de una escritura parcial y otro después de verificar los puntos, antes de activar. [Bloqueos consultivos de PostgreSQL](https://www.postgresql.org/docs/16/explicit-locking.html#ADVISORY-LOCKS) · [Escrituras e IDs de Qdrant](https://qdrant.tech/documentation/manage-data/points/)

### Checks para considerar terminado C1

| Check | Evidencia requerida |
| --- | --- |
| Instalación desde cero | Compose inicia PostgreSQL y Qdrant con imágenes fijadas. La migración arranca con volúmenes vacíos y el comando real de importación termina con una generación activa. |
| Paridad del corpus | Las 12 notas conservan bytes, rutas, huellas, texto y líneas. Comparar los fragmentos con el recorrido local fijado. El prototipo dio 22 fragmentos con esa configuración, cifra que se debe verificar en C1. Cada fragmento tiene un único punto de 384 dimensiones y el mismo ID que en PostgreSQL. Una nota vacía produce cero puntos. |
| Idempotencia y cambios | Repetir el mismo manifiesto mantiene generación, IDs y conteos, con cero llamadas nuevas al modelo. Al editar, renombrar o borrar, la nueva generación publica el resultado esperado. Una segunda fuente conserva sus filas y puntos. |
| Fallos y recuperación | Interrumpir tras escribir parte de los puntos y tras verificarlos todos antes de activar. En ambos casos se mantiene la generación anterior. El reintento publica el candidato una sola vez. Verificar también UTF-8 inválido y vectores ausentes o incompatibles. Una fuente vacía requiere confirmación explícita y solo puede retirar sus propios documentos y puntos. |
| Concurrencia | Dos importadores de la misma fuente se serializan. Un lector en curso resuelve una sola generación y la limpieza deja intactos sus puntos hasta que termina. Verificar que un candidato obsoleto queda fuera de la vista activa. |
| Validación final | Suite habitual, construcción del wheel, integración contra ambos servicios y corrida con el modelo real. Registrar el fallo inicial de los casos TDD y su resultado final, el SHA, los comandos, las versiones y los conteos observados. |

### Equipo y orden de revisión de C1

La rama prevista es `codex/parte-4-c1-persistencia`, sobre el cierre local de C0. Codex preparará la rama y fijará el contrato entre el importador y los almacenes después del visto bueno. Los subagentes usarán `gpt-6.1-sol`. Dos implementadores se repartirán el código con alcances de escritura separados.

| Rol | Responsabilidad y alcance |
| --- | --- |
| Implementación de almacenamiento | Migraciones, clientes PostgreSQL/Qdrant, dependencia `storage`, Compose local y pruebas focalizadas de almacenamiento. Entrega primero la interfaz que usa el siguiente paquete. |
| Implementación de ingesta | CLI, reutilización del fragmentador, manifiesto, IDs, idempotencia, activación y limpieza. Escribe el importador, los cambios necesarios de fragmentación y sus pruebas unitarias. Integra sobre el contrato validado de almacenamiento. |
| QA independiente | Prepara casos de aceptación mientras avanzan los implementadores. Es dueño de los tests de aceptación de la CLI y de la integración que cruza ambos servicios. Ejecuta los checks de la tabla y reporta qué pasó, qué falló y cómo reproducirlo. |
| Crítica independiente | Revisa en modo de lectura el diff integrado antes de la entrega. Busca ventanas donde se vea una carga parcial, carreras con la limpieza, retroceso de generación y cruces entre fuentes. Entrega hallazgos reproducibles al implementador correspondiente. |

Codex integra en ese orden, verifica los hallazgos de QA y crítica y vuelve a ejecutar los checks sobre el SHA candidato. Como juez final, resuelve o documenta cada hallazgo antes de presentar los commits, el diff y la evidencia a Ricardo. Cierra los subagentes al integrar sus entregas. Ricardo y Codex revisan juntos C1 antes de avanzar a C2.

## C2 · Las tres herramientas MCP

**Objetivo y dependencia.** Con C1 revisado, servir el snapshot publicado mediante el ejecutable instalado y stdio. El backend de archivos sigue siendo el predeterminado.

1. `feat(mcp): read and search published PostgreSQL documents`. Añadir la selección explícita `VAULT_BACKEND=persistent` en `server.py` y conectar `read_note` y `search_notes` a PostgreSQL. Probar normalización de líneas, `casefold`, archivos vacíos, rutas relativas, límites y recorte de salida en `tests/test_server.py` y en la integración persistente.
2. `feat(mcp): rank active fragments with Qdrant`. Usar el MiniLM existente para la consulta. Filtrar los puntos por los pares activos de fuente y generación, recuperar sus fragmentos en SQL y aplicar el desempate antes de limitar y redondear. Si el corte de Qdrant cae en un empate, ampliar el resultado hasta cubrirlo. Cubrir más empates que el límite y caída de Qdrant con una sesión MCP ya abierta. [Búsqueda exacta y filtros en Qdrant](https://qdrant.tech/documentation/search/search/)

**Cierre.** Ejecutar las tres herramientas con una sesión MCP que lance el servidor instalado sin montar el corpus. Comparar los cinco primeros resultados y las líneas del control de C0 con el backend local. Verificar que una edición y una baja aparecen después de publicar, que una llamada inválida permite continuar la sesión y que lectura y búsqueda literal siguen disponibles con Qdrant detenido.

## C3 · Wikipedia y el propio código

**Objetivo y dependencia.** Con C2 revisado, dar al importador dos entradas reproducibles que usen el mismo mecanismo de publicación de C1.

1. `feat(ingest): import pinned Wikipedia revisions in English and Spanish`. Añadir `ingest wikipedia` con la revisión 163987967 de «PostgreSQL» (es) y la 1265468342 de «Information retrieval» (en). Probar que actualizar un idioma conserva el otro. [Revisiones verificadas](C0-baseline.md#referencias-para-las-siguientes-pruebas) Separar descarga y conversión para probar desde una copia local. Conservar atribución, licencia, hashes y vínculo a la revisión. Probar un hash inesperado y un documento de varias partes sin desplegar una importación incompleta.
2. `feat(ingest): import this repository from an immutable Git tree`. Añadir `ingest codebase` para `ricardogr07/theguildit-repos`. Usar archivos regulares de Python y Markdown en `projects/` más el `README.md` raíz como selección inicial. Leer blobs en un SHA completo, conservar ruta y línea originales y permitir que la CLI emita un manifiesto ordenado para C6. Probar renombres, bajas, exclusión de binarios y enlaces, y reintentos con el mismo SHA.

**Cierre.** Con las fuentes cargadas junto con el vault, abrir desde MCP una cita de cada Wikipedia y otra del blob al SHA exacto. Usar dos commits locales para comprobar alta, edición y baja del código sin cambiar las otras fuentes. Conciliar rutas largas y colisiones antes de publicar.

## C4 · Compose, recuperación y cliente remoto local

**Objetivo y dependencias.** Con C2 y C3 revisados, levantar el mismo conjunto que se usará en Azure y probarlo con Claude Code por HTTPS local.

1. `feat(compose): package MCP and importer with private data services`. Extender la imagen CPU existente para la aplicación persistente, fijar las dos imágenes de datos y añadir Compose para proxy, MCP e importador. Montar el corpus solo en el importador del vault. Probar arranque desde volúmenes nuevos, pesos incluidos, servicios internos y permisos de lectura de las herramientas.
2. `feat(mcp): expose authenticated Streamable HTTP`. Añadir Streamable HTTP en `/mcp`, Caddy con TLS y tokens revocables de lectura para probadores. Desde Claude Code verificar las tres llamadas, TLS, token incorrecto o ausente, origen rechazado y recuperación después de un error.
3. `feat(mcp): bound demo request rates and concurrency`. Probar cuotas por token y global, límite de consultas semánticas simultáneas y rechazo con `429` y `Retry-After`. Acotar tamaño y tiempo de petición. Verificar que dos tokens funcionan, que un consumo individual no agota la cuota del otro y que las consultas se recuperan al liberar capacidad.
4. `docs(ops): capture restore and sizing evidence`. Rehacer los contenedores, restaurar PostgreSQL en un entorno limpio, regenerar los puntos y comparar resultados MCP. Medir memoria máxima, latencia y CPU con consulta e importación simultáneas. Registrar versión de Compose, imágenes, cliente, manifiesto e incidente simulado.

**Cierre.** Un segundo checkout reproduce el demo y la restauración. Publicar en la revisión de C4 las mediciones que orientarán la talla, disco y presupuesto de C5.

## C5 · Demostración en Azure

**Objetivo y dependencias.** Con C4 revisado y con autorización de recursos y gasto, desplegar con Terraform la demo probada en local. Confirmar talla, región, DNS, retención, techo de gasto y personas con acceso. Mantener una instancia disponible para las pruebas hasta que el operador ejecute `down`.

1. `feat(terraform): provision the demo and persistent data resources`. Añadir el módulo de Terraform en `infra/azure/mcp-vault` para red, NSG, IP, discos y cero o una VM. Fijar el proveedor, usar estado remoto con bloqueo y separar el disco de datos, la IP y el DNS de los recursos de cómputo. El arranque monta el disco por UUID antes de iniciar Compose. Verificar `terraform fmt -check`, `terraform validate` y los planes de ambos valores de `instance_count`. [Backend de Azure para Terraform](https://developer.hashicorp.com/terraform/language/backend/azurerm)
2. `feat(ops): add demo up and down commands`. `up` aplica el plan para una VM y espera disponibilidad de MCP. `down` valida el plan para cero VM, drena y detiene los servicios, y aplica la bajada. Probar las operaciones repetidas. Un plan de bajada debe conservar el disco y la IP. Documentar los cargos persistentes y el procedimiento separado de retirada.
3. `docs(azure): record public demo and up/down evidence`. Con una credencial de prueba verificar HTTPS desde fuera de la VM, las tres herramientas, expiración o revocación, los límites de uso y los puertos privados. Registrar los resultados de `1 → 0 → 1`, la restauración y el consumo observado.

**Cierre.** El ciclo retira el cómputo en `down` y recupera el mismo DNS, el mismo disco y la misma generación en `up`, sin reingesta. Dos probadores pueden consultar por HTTPS con sus credenciales y el exceso de solicitudes recibe `429` con `Retry-After`. Registrar la demo disponible al finalizar el ensayo.

## C6 · GitHub Actions ingiere su propio repositorio

**Objetivo y dependencias.** Con el importador de C3, un destino persistente probado y autorización para habilitar el workflow, dejar trazabilidad desde el evento en `theguildit-repos` hasta el SHA disponible en MCP. Las pruebas del consumidor pueden comenzar localmente antes de desplegar C5.

1. `feat(ingest): consume and confirm codebase deployment requests`. Añadir al importador un modo que lea solicitudes pendientes por conexión saliente. Verificar repositorio, workflow, ref, run, artefacto y huellas. Comparar por separado el digest del artefacto y el hash del manifiesto reproducido a partir del SHA. Proponer una identidad de GitHub App limitada a este repositorio, con permisos de lectura de contenido y Actions y escritura de estados de despliegue. Probar solicitudes repetidas, estado anterior a la publicación, un SHA superado, una PR no elegible y fallos recuperables. [API de artefactos](https://docs.github.com/en/rest/actions/artifacts) · [Estados de despliegue](https://docs.github.com/en/rest/deployments/statuses)
2. `ci: request codebase ingestion from master`. Añadir `.github/workflows/reingest-codebase.yml` en el propio repositorio. Empezar con despacho manual en `master`; incorporar el disparador de push después de validar el recorrido. Hacer checkout del SHA del evento, emitir el manifiesto, crear la solicitud con ese SHA y `auto_merge: false`, y esperar el recibo de la VM con un tiempo máximo. La VM valida el run aunque aún esté en curso y registra su estado terminal para esa solicitud. Así puede entregar el recibo al mismo workflow que está esperando. El importador publica solo la fuente de código y verifica que la rama y la generación activa permitan avanzar. [Eventos de Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) · [Creación de despliegues](https://docs.github.com/en/rest/deployments/deployments)

**Cierre.** Un despacho manual y un push registran el SHA y el ID de ejecución. Una prueba con dos commits demuestra alta, edición, baja y cita al SHA nuevo. Un reintento de ese SHA conserva IDs y conteos. Un trabajo anterior que termine tarde queda superado. Un fallo antes de activar conserva el snapshot publicado. Si PostgreSQL confirma y la VM cae antes de emitir el recibo, el consumidor debe reconocer el SHA activo al reintentar y emitir el recibo sin reindexar. Ante un timeout, el workflow informa falta de confirmación.

## C7 · Entrega editorial

**Objetivo y dependencia.** Con evidencia técnica revisada, acordar el checkpoint de código y preparar el paquete de la parte 4 en `theguildit-content`.

1. `docs(editorial): structure verified part 4 walkthrough`. Fijar referencias al checkpoint autorizado, seleccionar ejemplos y registrar el alcance de las pruebas.
2. `docs(editorial): prepare part 4 manuscript and HTML`. Redactar el tutorial cuando se autorice, revisar afirmaciones y regenerar el HTML con el flujo editorial del repositorio. Incorporar imágenes por la revisión editorial correspondiente.

**Cierre.** Evidencia técnica, Markdown y HTML revisados. La entrega al foro queda sujeta a la autorización de publicación de Ricardo.

## Validación transversal y preparación para revisión

Desde `projects/mcp-vault-search`, usar las entradas existentes para validar el paquete y el transporte stdio. La prueba de integración en `tests/integration` y `compose.storage.yaml` se incorporan en C1. Ejecutarlas con un proyecto Compose dedicado por corrida y con una base y colección descartables inicializadas por las pruebas. La suite de integración descubre los puertos locales a partir del nombre del proyecto.

```powershell
git diff --check
uv run --locked --python 3.11 python -m unittest discover -s tests -v
uv build
```

```powershell
$env:GUILDIT_COMPOSE_PROJECT = 'guildit-c1-' + [guid]::NewGuid().ToString('N')
docker compose -p $env:GUILDIT_COMPOSE_PROJECT -f compose.storage.yaml config -q
if ($LASTEXITCODE -ne 0) { throw 'Configuración Compose inválida' }
try {
    docker compose -p $env:GUILDIT_COMPOSE_PROJECT -f compose.storage.yaml up --wait -d
    if ($LASTEXITCODE -ne 0) { throw 'No se iniciaron los servicios de prueba' }
    uv run --locked --python 3.11 --extra storage --extra semantic python -m unittest discover -s tests/integration -v
    if ($LASTEXITCODE -ne 0) { throw 'Falló la integración de almacenamiento' }
} finally {
    docker compose -p $env:GUILDIT_COMPOSE_PROJECT -f compose.storage.yaml down
}
```

Antes de entregar cada tramo para revisión, comprobar el diff, el alcance de la rama, las pruebas del checkpoint y sus evidencias. Para una futura PR, confirmar autorización de envío y conservar el SHA local revisado, el estado de CI observado y los requisitos de la etapa siguiente. El inicio de la implementación de C1 espera el visto bueno de Ricardo para ese tramo. Para ejecutar sus pruebas de integración harán falta Docker Compose, las dos imágenes y las dependencias fijadas.
