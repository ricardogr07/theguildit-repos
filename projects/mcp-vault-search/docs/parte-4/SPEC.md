# Parte 4 · Especificación del buscador MCP persistente

**Estado de C0.** Ricardo confirmó dos requisitos: PostgreSQL junto con Qdrant y la autoingesta de `ricardogr07/theguildit-repos` con GitHub Actions. La aprobación del resto de C0 y su backlog sigue pendiente. La [línea base](C0-baseline.md) registra las pruebas de la parte 3 y los [ADR](ADR.md) describen la implementación propuesta.

## Resultado que debe poder observar un lector

Desde Claude Code, el lector podrá buscar, abrir y citar documentos del vault, artículos de Wikipedia y archivos del propio repositorio. En la VM Linux con Docker Compose, PostgreSQL conservará los documentos, las líneas y su procedencia. Qdrant buscará los fragmentos por similitud con el embedding de la consulta. Después de integrar un cambio en `master`, el workflow del repositorio actualizará su corpus de código y una consulta MCP permitirá abrir el archivo en ese commit. El backend de archivos por stdio seguirá disponible para reproducir la parte 3.

## Contratos y aceptación

| ID | Comportamiento comprobable | Prueba de aceptación |
| --- | --- | --- |
| R1 · Identidad | PostgreSQL guarda la fuente, generación, revisión, contenido UTF-8, ruta lógica, hash, ordinal, texto y líneas inclusivas desde 1. Conserva documentos vacíos. Cada fragmento tiene un ID compartido con su punto Qdrant, un vector unitario finito de 384 dimensiones y versiones de modelo, extractor y fragmentador identificables. | Importar las doce notas originales. Comparar bytes, líneas, número de fragmentos e IDs en ambos servicios contra el manifiesto. Una nota vacía se puede leer y aporta cero puntos. Rechazar colisiones de ruta antes de publicar. |
| R2 · Sincronización | Solo es visible la generación activa de cada fuente. Preparar el lote por separado, verificar los puntos de Qdrant y después activar la generación en PostgreSQL. Una ausencia solo cuenta como baja en un snapshot completo y válido de esa fuente. Vaciar una fuente poblada requiere intención explícita. | Cortar la importación después de escribir algunos puntos y también después del último punto, antes de activar. El lector sigue viendo la generación anterior. Reintentar el mismo lote converge sin duplicados. Cubrir dos escritores, altas, bajas, renombres, UTF-8 inválido y cambios de fragmentador. Otra fuente conserva sus documentos y vectores. |
| R3 · Contrato MCP | Mantener firmas, formatos y errores de las tres herramientas de solo lectura. PostgreSQL atiende búsqueda literal con `casefold` y lectura con truncado a 20 000 caracteres. La semántica usa Qdrant con coseno exacto en el laboratorio y completa texto, ruta y líneas desde PostgreSQL. Conservar límites 1–50, extractos de hasta 500 caracteres y campos `path`, `text`, `line_start`, `line_end`, `score`. Ordenar por similitud, luego por ruta y ordinal y redondear a cuatro decimales al final. | Comparar los cinco primeros y las líneas con el backend local sobre el mismo corpus. Incluir más empates que el límite, ruta externa, consulta vacía, índice vacío y sesión recuperable después de un error. Con Qdrant fuera de servicio, lectura y búsqueda literal siguen disponibles y la búsqueda semántica informa el fallo. |
| R4 · Fuentes | Conservar las rutas del vault y prefijos propios para Wikipedia y código. Cada fuente tiene una identidad estable. Para código, cada resultado permite llegar al blob y a las líneas del commit indexado. | Importar una revisión real de Wikipedia y un SHA de este repositorio. Repetir con entradas locales fijadas. Verificar atribución, hashes, cita al original y aislamiento de las bajas. |
| R5 · Operación | MCP arranca con los pesos incluidos y sin montar el corpus. PostgreSQL y Qdrant persisten en volúmenes independientes. La VM expone el endpoint MCP autenticado sobre HTTPS. | Recrear ambos contenedores y comparar el manifiesto activo y las tres llamadas MCP. Restaurar PostgreSQL en un entorno limpio y reconstruir Qdrant desde sus fragmentos con el modelo fijado. Comprobar permisos de lectura, puertos privados y rechazo de credenciales inválidas. |
| R6 · Autoingesta con Actions | El workflow vive en `ricardogr07/theguildit-repos` e ingiere el árbol permitido de ese mismo repositorio al SHA del evento. Se dispara en `push` a `master` y admite `workflow_dispatch` sobre esa rama. Publica solo la fuente de código y registra el SHA, el ID de ejecución, las altas, los cambios y las bajas. | Probar dos commits con un alta, una edición y un borrado. El resultado MCP enlaza al segundo SHA. Al repetirlo, los conteos e IDs son estables y no se recalculan embeddings. Reintentar el primero después no sustituye al segundo. Un fallo de Qdrant deja publicada la generación anterior e impide registrar éxito. |

La edición de una nota en el backend de archivos puede invalidar el resultado semántico hasta reconstruir el índice. En el backend persistente cada consulta ve la última generación publicada. La paridad se mide sobre snapshots equivalentes.

## Backlog y checkpoints

Para cada incremento de código, empezar con la prueba indicada, observar su fallo e implementar lo necesario para que pase. Conservar en la evidencia el SHA, comando, versiones y resultado. Distinguir pruebas con sustitutos, integración con ambos servicios, pesos reales y conexión del cliente.

| Orden | Dependencia | Primer caso y criterio de cierre |
| --- | --- | --- |
| C0 · Especificación y baseline | Parte 3 integrada | Revisar los ADR, las pruebas registradas y este backlog. Cierra con la aprobación de Ricardo. |
| C1 · Persistencia PostgreSQL + Qdrant | C0 aprobado | Interrumpir una actualización entre los dos servicios y verificar que sigue visible la generación anterior. Cerrar con las doce notas, reintento, concurrencia y aislamiento entre fuentes en servicios reales. |
| C2 · Lectura MCP | C1 | Ejecutar por stdio sin carpeta montada. Cerrar con paridad, límites, empates, edición visible tras publicación y comportamiento con Qdrant caído. |
| C3 · Wikipedia y el propio codebase | C2 | Importar por CLI una revisión de Wikipedia y un commit de `theguildit-repos`. Probar localmente dos commits y una baja con el mismo importador que ejecutará Actions. |
| C4 · Compose y cliente remoto local | C2 y C3 | Probar recreación, restauración, roles y conexión de Claude Code por HTTPS. Medir memoria y latencia con búsquedas e importación concurrentes. |
| C5 · Azure de demostración | C4 y autorización de recursos y presupuesto | Repetir el ensayo con las mismas imágenes fijadas, DNS, TLS y las dos bases privadas. Verificar recuperación y retirada. |
| C6 · Autoingesta con GitHub Actions | C3, destino persistente probado y autorización para activar Actions | Ejecutar el workflow del propio repositorio por despacho manual y después por push. Cerrar R6 con el SHA confirmado en PostgreSQL, los puntos activos en Qdrant y la consulta MCP con cita a ese commit. |
| C7 · Entrega editorial | Evidencia técnica revisada | Acordar nuevo checkpoint y preparar el material de la parte 4 en el repositorio editorial para su aprobación. |

**Decisión pendiente.** Revisar el mecanismo de publicación entre los dos servicios, el acceso del workflow al importador y el orden C1–C7. El presupuesto y la activación de Actions corresponden a sus propios checkpoints.
