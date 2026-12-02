# Demo local de C4

`compose.demo.yaml` usa la imagen CPU `service` con MiniLM incluido, sin descargas
al arrancar. `docker build .` conserva el destino final `ready` y stdio.
Las dependencias CPU se exportan de `uv.lock` con los extras semantic, storage y
wikipedia mediante `py scripts/export_cpu_requirements.py`.

## Configuración

Exportar `GUILDIT_DATA_ROOT` con un directorio absoluto persistente y
`GUILDIT_SECRETS_DIR` con otro directorio privado fuera del repositorio. Crear allí
archivos UTF-8 sin BOM: `db_admin_password`, `db_reader_password`,
`db_writer_password`, `qdrant_reader_key`, `qdrant_writer_key`. Usar valores aleatorios
independientes, por ejemplo 32 bytes hexadecimales. `mcp_tokens.json` contiene
`{"tester-id":"sha256-hex-del-token"}`; entregar el token original solo al probador.
Los archivos deben poder ser leídos por UID 10001 en el contenedor de aplicación;
Compose local monta secretos como archivos y no aplica un cambio de propietario.
No guardar tokens, passwords, backups ni contenido privado en Git.

```sh
docker compose -f compose.demo.yaml build mcp
docker compose -f compose.demo.yaml up -d db qdrant
docker compose -f compose.demo.yaml --profile tools run --rm importer
docker compose -f compose.demo.yaml up -d mcp caddy
docker compose -f compose.demo.yaml port caddy 443
```

El importador monta `GUILDIT_VAULT_PATH` en `/vault` (predeterminado: fixture pública)
y `GUILDIT_IMPORT_ROOT` en `/imports` (predeterminado: `docker/fixtures`), ambos de
solo lectura. Se puede reemplazar el comando tras `importer`, por ejemplo
`python -m mcp_vault_search.ingest codebase /imports/repo --sha SHA_COMPLETO`.
Consultar `python -m mcp_vault_search.ingest --help` para Wikipedia y sus revisiones
fijadas de C3. Solo el importador tiene un puente separado para salida a Internet;
la base y Qdrant conservan una red interna sin puertos del host. MCP no monta fuentes.

La aplicación lee `GUILDIT_DATABASE_PASSWORD_FILE` y
`GUILDIT_QDRANT_API_KEY_FILE` en su proceso, forma `GUILDIT_POSTGRES_DSN` con el rol
reader o writer y ejecuta el argv recibido. El lector tiene SELECT; el importador
INSERT/UPDATE/DELETE, sin permisos de crear tablas o roles. La inicialización SQL
solo corre sobre almacenamiento PostgreSQL vacío. Cambiar archivos no cambia los
passwords de roles existentes: rotarlos con un procedimiento SQL explícito.

## HTTPS y persistencia

Solo Caddy publica `127.0.0.1:puerto-dinámico` por defecto, y solo reenvía `/mcp`.
`/healthz` queda interno. Instalar la CA de Caddy desde
`$GUILDIT_DATA_ROOT/caddy-data/caddy/pki/authorities/local/root.crt` en el almacén
que use el cliente y conectar a `https://localhost:PUERTO/mcp`.
No desactivar verificación TLS. Si se usa Origin, incluir el origen completo con
puerto en `VAULT_HTTP_ALLOWED_ORIGINS` antes de recrear MCP.

El límite predeterminado de trabajo concurrente es ocho solicitudes en
`VAULT_HTTP_MAX_IN_FLIGHT`, con una sola búsqueda semántica simultánea.
Una solicitud vencida ocupa su lugar hasta que termina el trabajo subyacente.

En C5, reutilizar exactamente estos servicios y un disco de datos persistente
montado en `GUILDIT_DATA_ROOT`. El ciclo de cero/una VM debe conservar el disco y
volver a montarlo antes de `up`; el disco del SO efímero no satisface ese contrato.
`down` conserva los directorios del host. No borrar ni cambiar la raíz entre ciclos.
Este bind explícito evita que la persistencia dependa del directorio interno de Docker.
La retención, backups y la política de borrado del disco se fijan en C5.

Para TLS público, seleccionar `GUILDIT_CADDYFILE=./docker/Caddyfile.public`,
`GUILDIT_DOMAIN`, `GUILDIT_ACME_EMAIL`, `GUILDIT_HTTPS_BIND=0.0.0.0` y
`GUILDIT_HTTPS_PORT=443`; DNS y entrada 443 deben resolver a esa VM. El cliente ACME
usa TLS-ALPN-01 en 443; no se publica 80 por defecto. El entorno local conserva TLS
interno sin solicitar certificados públicos. Mantener los datos de Caddy conserva
su CA local o sus certificados públicos tras recrear contenedores.

## Restaurar una copia lógica

Ejecutar en el origen desde el proyecto Compose de la demo. Guardar `vault.dump`
en almacenamiento privado con la misma protección que los documentos indexados.

```sh
docker compose -f compose.demo.yaml exec -T db \
  pg_dump --data-only -Fc --no-owner --no-acl -U guildit_admin -d guildit -f /tmp/vault.dump
docker compose -f compose.demo.yaml cp db:/tmp/vault.dump ./vault.dump
```

En el destino, configurar secretos y un `GUILDIT_DATA_ROOT` nuevo y vacío.
Elegir un nombre Compose distinto si ambos proyectos corren en el mismo host.
Iniciar solo PostgreSQL y Qdrant. Compose crea el esquema y los roles; el dump
de datos ordena las tablas según sus claves foráneas. `pg_restore` conserva
las restricciones y carga los datos en una transacción. Mantener MCP detenido
hasta terminar la reconstrucción y conservar la copia hasta comparar resultados.

```sh
docker compose -f compose.demo.yaml up -d --wait db qdrant
docker compose -f compose.demo.yaml cp ./vault.dump db:/tmp/vault.dump
docker compose -f compose.demo.yaml exec -T db \
  pg_restore --data-only --single-transaction --exit-on-error \
    -U guildit_admin -d guildit /tmp/vault.dump
docker compose -f compose.demo.yaml --profile tools run --rm importer \
  python -m mcp_vault_search.rebuild_vectors
docker compose -f compose.demo.yaml up -d --wait mcp caddy
```

Confiar en la CA del destino para comprobar las tres herramientas. Comparar la
generación informada por la reconstrucción con la del origen y comprobar que la
búsqueda literal, el primer resultado semántico y la lectura coincidan.
