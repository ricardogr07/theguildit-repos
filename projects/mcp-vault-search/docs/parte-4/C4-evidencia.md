# Evidencia local de C4

Entorno Windows con Docker Compose v5.1.4 y contenedores Linux. Se construyó
la imagen CPU con MiniLM fijado en `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`
y se usó solo la fixture pública `demo.md`.

| Comprobación | Resultado observado |
| --- | --- |
| Suite del paquete y distribución | 183 pruebas en el entorno del checkout y construcción de wheel y sdist. |
| HTTPS local | TLS verificado con la CA de Caddy. El SDK MCP llamó a las tres herramientas y el primer resultado semántico fue `demo.md`. |
| Credenciales y cuotas | 401 sin token, con token incorrecto y con token revocado. 403 con origen ajeno. 429 con `Retry-After` de 42 s en la última prueba. El segundo token siguió funcionando. |
| Aislamiento | PostgreSQL, Qdrant y MCP quedaron sin puertos publicados. SELECT y lectura de Qdrant funcionaron. Ambos almacenes rechazaron escrituras de los lectores. |
| Recuperación | Se paró el origen y se restauró una copia de datos en PostgreSQL recién inicializado. Qdrant partió vacío y reconstruyó un punto para la misma generación `499c034ca8a1925e5749cf1e02dfe5c865da80c4730f41c1f8b70374544a8d16`. Coincidieron el primer resultado semántico y el conteo literal. La lectura funcionó en ambos entornos. |
| Cliente | Claude Code 2.1.332 conectó al destino restaurado por HTTPS e invocó `search_notes`, `search_semantic` y `read_note`. El proceso devolvió código 0. |

Se corrigió el orden de restauración tras detectar una clave foránea que la
primera copia completa no respetó al restaurar solo datos. El procedimiento
probado genera desde el origen un dump lógico `--data-only` y lo restaura
sobre el esquema inicializado por Compose.
[Pasos de restauración](../../docker/README.md#restaurar-una-copia-lógica)

Dos muestras de `docker stats`, con los modelos de MCP e importador cargados,
sumaron 1.24 y 1.39 GiB entre los cinco contenedores. En una muestra el
importador llegó a 106.21 % de CPU según Docker. Se usó una nota y un vector.
Estas muestras orientan el ensayo de la VM de 4 GiB. En la misma fixture, el
verificador `--warm-queries 5` midió 15.35 s con carga inicial del modelo, y
359 ms de mediana y 371 ms de máximo en las cinco consultas siguientes.
La carga y la latencia con varias fuentes quedan para otra medición.
