# Reingesta del propio repositorio

El workflow `reingest-codebase.yml` vive en `ricardogr07/theguildit-repos`.
Un despacho manual desde `master` fija el SHA del evento y emite el manifiesto
de C3. El disparador de push se habilita con la variable
`MCP_CODEBASE_PUSH_ENABLED=true` después de comprobar el despacho.

Actions carga un ZIP inmutable con un manifiesto JSON UTF-8 y crea un deployment
en `mcp-codebase-ingest`. El proceso en la VM consulta GitHub por una conexión
saliente. Contrasta la rama, la ejecución, el intento, el SHA, el digest del ZIP
y el manifiesto con el árbol Git. La publicación vuelve a comprobar `master` bajo
el bloqueo de la fuente de código. Las otras fuentes conservan su generación.
El recibo incluye el SHA activo, su generación y los conteos de documentos y
fragmentos, una vez verificados los puntos.
[Artefactos de GitHub Actions](https://docs.github.com/en/rest/actions/artifacts)
· [Estados de despliegue](https://docs.github.com/en/rest/deployments/statuses)

Si vence la espera de Actions, el workflow informa la falta de un recibo
y deja una solicitud en cola. En la próxima ventana, la VM comprueba si el
SHA sigue vigente y el artefacto sigue disponible. Si la base confirmó antes
de perder el recibo, la VM vuelve a comprobar el SHA activo, los documentos y
los puntos para reparar el recibo. Si `master` avanzó, marca la solicitud
anterior como superada. Los artefactos se conservan siete días.

## Identidad y operación en la VM

Instalar una GitHub App para este repositorio y conceder Actions y Contents en
lectura y Deployments en escritura. El proceso solicita un token temporal
limitado al repositorio y lo entrega por stdin al importador. Guardar la
clave privada de la aplicación como
`/srv/guildit-demo/secrets/github-app.pem` y el siguiente archivo como
`/srv/guildit-demo/secrets/github-app.env`. Ambos pertenecen a root con modo
`0600`. Nunca incluirlos en el paquete de código ni en el estado Terraform.
[Tokens de instalación de GitHub App](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app)

```dotenv
GUILDIT_GITHUB_APP_ID=<numeric-app-id>
GUILDIT_GITHUB_INSTALLATION_ID=<numeric-installation-id>
```

El despliegue de la VM activa el timer si encuentra ambos archivos y las
unidades de este proyecto. Si se agrega la credencial después de desplegar,
cargar las unidades desde el release activo.

```sh
cd /opt/guildit-demo/current/projects/mcp-vault-search
sudo install -m 0644 docker/codebase/guildit-codebase.service docker/codebase/guildit-codebase.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now guildit-codebase.timer
sudo journalctl -u guildit-codebase.service
```

El timer comprueba que Compose esté activo y comparte el bloqueo del host con
el arranque y el apagado. Al vencer el tiempo, retira el contenedor
de su propia ejecución antes de liberar el bloqueo.

## Evidencia pendiente de GitHub y Azure

Durante una ventana con la VM activa, ejecutar primero un despacho manual
en `master` y cotejar su SHA y generación con las citas en MCP. Habilitar luego
la variable del disparador. Usar un incremento que agregue, edite y retire
archivos de muestra permitidos por C3. Validar el nuevo SHA en los enlaces,
la ausencia del archivo borrado, el reintento y el rechazo del trabajo
superado. La suite local usa respuestas de GitHub simuladas.
