# Parte 4 · Especificación del buscador MCP persistente

**Estado.** Ricardo aprobó C0 con Wikipedia en inglés y español y una demo de Azure administrada con Terraform, con arranque, apagado y límites de uso. C1 está preparado para revisión antes de implementar. La [línea base](C0-baseline.md) registra las pruebas de la parte 3 y los [ADR](ADR.md) describen la implementación propuesta.

## Resultado que debe poder observar un lector

Desde Claude Code, el lector podrá buscar, abrir y citar documentos del vault, artículos de Wikipedia en inglés y español y archivos del propio repositorio. En la VM Linux con Docker Compose, PostgreSQL conservará los documentos, las líneas y su procedencia. Qdrant buscará los fragmentos por similitud con el embedding de la consulta. Después de integrar un cambio en `master`, el workflow del repositorio actualizará su corpus de código y una consulta MCP permitirá abrir el archivo en ese commit. El backend de archivos por stdio seguirá disponible para reproducir la parte 3.

## Contratos y aceptación

| ID | Comportamiento comprobable | Prueba de aceptación |
| --- | --- | --- |
| R1 · Identidad | PostgreSQL guarda la fuente, generación, revisión, contenido UTF-8, ruta lógica, hash, ordinal, texto y líneas inclusivas desde 1. Conserva documentos vacíos. Cada fragmento tiene un ID compartido con su punto Qdrant, un vector unitario finito de 384 dimensiones y versiones de modelo, extractor y fragmentador identificables. | Importar las doce notas originales. Comparar bytes, líneas, número de fragmentos e IDs en ambos servicios contra el manifiesto. Una nota vacía se puede leer y aporta cero puntos. Rechazar colisiones de ruta antes de publicar. |
| R2 · Sincronización | Solo es visible la generación activa de cada fuente. Preparar el lote por separado, verificar los puntos de Qdrant y después activar la generación en PostgreSQL. Una ausencia solo cuenta como baja en un snapshot completo y válido de esa fuente. Vaciar una fuente poblada requiere intención explícita. | Cortar la importación después de escribir algunos puntos y también después del último punto, antes de activar. El lector sigue viendo la generación anterior. Reintentar el mismo lote converge sin duplicados. Cubrir dos escritores, altas, bajas, renombres, UTF-8 inválido y cambios de fragmentador. Otra fuente conserva sus documentos y vectores. |
| R3 · Contrato MCP | Mantener firmas, formatos y errores de las tres herramientas de solo lectura. PostgreSQL atiende búsqueda literal con `casefold` y lectura con truncado a 20 000 caracteres. La semántica usa Qdrant con coseno exacto en el laboratorio y completa texto, ruta y líneas desde PostgreSQL. Conservar límites 1–50, extractos de hasta 500 caracteres y campos `path`, `text`, `line_start`, `line_end`, `score`. Ordenar por similitud, luego por ruta y ordinal y redondear a cuatro decimales al final. | Comparar los cinco primeros y las líneas con el backend local sobre el mismo corpus. Incluir más empates que el límite, ruta externa, consulta vacía, índice vacío y sesión recuperable después de un error. Con Qdrant fuera de servicio, lectura y búsqueda literal siguen disponibles y la búsqueda semántica informa el fallo. |
| R4 · Fuentes | Conservar las rutas del vault y prefijos propios para Wikipedia y código. Cada fuente tiene una identidad estable. Wikipedia separa las fuentes `es` y `en` por idioma y fija las revisiones. Para código, cada resultado permite llegar al blob y a las líneas del commit indexado. | Importar al menos una revisión real por idioma y un SHA de este repositorio. Repetir con entradas locales fijadas. Verificar atribución, hashes, cita al original y aislamiento de las bajas. |
| R5 · Operación | MCP arranca con los pesos incluidos y sin montar el corpus. PostgreSQL y Qdrant persisten en volúmenes independientes. Terraform gestiona una demo MCP para probadores por HTTPS, con límites de tasa y concurrencia y `up`/`down` para cero o una VM. | Recrear ambos contenedores y comparar el manifiesto activo y las tres llamadas MCP. Restaurar PostgreSQL en un entorno limpio y reconstruir Qdrant desde sus fragmentos con el modelo fijado. Comprobar roles de lectura, puertos privados, rechazo de credenciales y `429` al agotar la cuota. Verificar que `1 → 0 → 1` conserva el disco, el DNS y la generación publicada. |
| R6 · Autoingesta con Actions | El workflow vive en `ricardogr07/theguildit-repos` e ingiere el árbol permitido de ese mismo repositorio al SHA del evento. Se dispara en `push` a `master` y admite `workflow_dispatch` sobre esa rama. Publica solo la fuente de código y registra el SHA, el ID de ejecución, las altas, los cambios y las bajas. | Probar dos commits con un alta, una edición y un borrado. El resultado MCP enlaza al segundo SHA. Al repetirlo, los conteos e IDs son estables y no se recalculan embeddings. Reintentar el primero después no sustituye al segundo. Un fallo de Qdrant deja publicada la generación anterior e impide registrar éxito. |

La edición de una nota en el backend de archivos puede invalidar el resultado semántico hasta reconstruir el índice. En el backend persistente cada consulta ve la última generación publicada. La paridad se mide sobre snapshots equivalentes.

## Backlog y checkpoints

El [plan de implementación](PLAN.md) desarrolla cada checkpoint en commits, comprobaciones y criterios de cierre. Su lista de cierre registra las decisiones de C0 y enlaza la revisión previa a implementar C1.

| Orden | Dependencia | Primer caso y criterio de cierre |
| --- | --- | --- |
| C0 · Especificación y baseline | Parte 3 integrada | Aprobado por Ricardo con los ajustes registrados en el plan. |
| C1 · Persistencia PostgreSQL + Qdrant | C0 aprobado y visto bueno del alcance de C1 | Interrumpir una actualización entre los dos servicios y verificar que sigue visible la generación anterior. Cerrar con las doce notas, reintento, concurrencia y aislamiento entre fuentes en servicios reales. |
| C2 · Lectura MCP | C1 | Ejecutar por stdio sin carpeta montada. Cerrar con paridad, límites, empates, edición visible tras publicación y comportamiento con Qdrant caído. |
| C3 · Wikipedia y el propio codebase | C2 | Importar por CLI una revisión de cada idioma de Wikipedia y un commit de `theguildit-repos`. Probar localmente dos commits y una baja con el mismo importador que ejecutará Actions. |
| C4 · Compose y cliente remoto local | C2 y C3 | Probar recreación, restauración, roles, conexión de Claude Code por HTTPS y límites de la demo. Medir memoria y latencia con búsquedas e importación concurrentes. |
| C5 · Azure de demostración | C4 y autorización de recursos y presupuesto | Desplegar con Terraform y verificar por HTTPS la demo, los límites de uso y el ciclo `up`/`down` con conservación de datos. |
| C6 · Autoingesta con GitHub Actions | C3, destino persistente probado y autorización para activar Actions | Ejecutar el workflow del propio repositorio por despacho manual y después por push. Cerrar R6 con el SHA confirmado en PostgreSQL, los puntos activos en Qdrant y la consulta MCP con cita a ese commit. |
| C7 · Entrega editorial | Evidencia técnica revisada | Acordar nuevo checkpoint y preparar el material de la parte 4 en el repositorio editorial para su aprobación. |

El presupuesto de Azure y la activación de Actions se revisan en sus respectivos checkpoints.
