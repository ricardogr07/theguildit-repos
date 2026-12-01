# Demo de Azure con una sola VM

Usar la suscripción `AZ-900`, East US y el DNS de Azure. El servidor usa Compose
de C4 con PostgreSQL, Qdrant y TLS sobre `/mcp`. El NSG permite HTTPS y restringe
SSH a la IPv4 del operador. La VM Ubuntu tiene 2 vCPU y 8 GiB. El disco de datos
E2 de 8 GiB conserva la base, el índice, los certificados y los secretos.
El disco S4 del SO se elimina al aplicar `down`.

## Presupuesto de referencia

| Concepto en un mes de 31 días | Tarifa usada | Estimación USD |
| --- | ---: | ---: |
| Standard_D2as_v4, hasta 31 horas | 0.096/h | 2.98 |
| Disco de datos Standard SSD E2 de 8 GiB | 0.60/mes | 0.60 |
| IPv4 Standard retenida, hasta 744 horas | 0.005/h | 3.72 |
| Disco del SO Standard HDD S4 conservado el mes completo | 1.536/mes | 1.54 |
| **Subtotal** | | **8.83** |

El cálculo reserva aproximadamente 1.17 USD del límite de 10 USD para el estado
remoto, operaciones y transferencia. Consultar las tarifas aplicables antes
de encender y vigilar el coste real en AZ-900. El presupuesto de Azure envía
alertas y la programación desasigna la VM. El consumo, el almacenamiento y el
tráfico pueden generar cargos adicionales. `down` conserva los costes de IP y
disco de datos. [Tarifas minoristas de Azure](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices)
· [Cobro según el estado de la VM](https://learn.microsoft.com/en-us/azure/virtual-machines/states-billing)
· [Presupuestos de Azure](https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets)

AZ-900 reportó 10 vCPU disponibles para la familia DASv4 en East US.
La familia Basv2 devolvió cuota cero y el catálogo restringió `Standard_B2s`
para esta suscripción. La opción `vm_size` admite `Standard_B2als_v2` cuando
haya cuota de esa familia. [Cuotas por familia de VM](https://learn.microsoft.com/en-us/azure/virtual-machines/quotas)

`up` abre una ventana de hasta una hora al día. Configurar una hora fija
`shutdown_utc` en UTC y arrancar entre 60 y 40 minutos antes. El apagado diario
queda en Azure y desasigna el cómputo aunque se cierre la terminal. Después del
apagado automático ejecutar `down` para retirar la VM y su disco de SO. Conservar
la hora de apagado a lo largo del mes para mantener la proyección. La prueba
externa usa únicamente datos públicos y un token distinto por probador.

## Configurar Terraform

1. Confirmar lectura sobre AZ-900 y registro de `Microsoft.Compute`,
   `Microsoft.Network`, `Microsoft.Storage` y `Microsoft.DevTestLab`.
2. Preparar una cuenta Azure Storage Standard LRS con HTTPS, acceso anónimo y
   claves compartidas deshabilitados. Crear un contenedor privado solo para
   estado. La identidad del operador necesita `Storage Blob Data Contributor`
   en el contenedor o en la cuenta si se usa solo para este estado. Mantener
   la cuenta y el contenedor fuera del grupo de la demo. Usar bloqueo nativo
   de Azure Blob y autenticación Entra. [Backend de AzureRM](https://developer.hashicorp.com/terraform/language/backend/azurerm)
3. Copiar `demo.tfvars.example` a `demo.tfvars` y `state.backend.hcl.example` a
   `state.backend.hcl`. Indicar el prefijo, el DNS libre y la IP /32 actual.
   Incluir solo la **clave pública** de SSH. Los archivos locales están ignorados.
4. Desde este directorio, inicializar el backend con la identidad elegida
   y comprobar el plan.

```powershell
$env:ARM_SUBSCRIPTION_ID = az account show --subscription AZ-900 --query id -o tsv
terraform init -reconfigure -backend-config=state.backend.hcl
python demo.py up --config demo.tfvars --preview
```

La variable de entorno selecciona la suscripción sin cambiar el contexto global
de Azure CLI. El operador comprueba estado remoto, RG, VM y horario en el plan
guardado. Una baja con sustituciones o con cambios en recursos persistentes se
rechaza. El plan guardado usa el bloqueo del backend durante plan y apply.
Ejecutar las operaciones desde un solo checkout de administración. En ese
checkout el comando serializa la operación completa, incluida la conexión SSH.

## Operar y comprobar el endpoint

```powershell
python demo.py up --config demo.tfvars --identity ruta-a-clave-privada --token-digests ruta-a-mapa.json
python demo.py down --config demo.tfvars --identity ruta-a-clave-privada
```

El argumento opcional `--token-digests` recibe un mapa como
`{"probador":"sha256-hex-de-su-token"}`. El token se comparte por un canal
privado. El wrapper confía en la clave host Ed25519 leída por el plano de
control de Azure, sube una copia de los archivos rastreados en `HEAD` y espera
un `401` anónimo por TLS con verificación normal. Para validar la demo hay que
conectar un cliente MCP con el token, invocar las tres herramientas y repetir
el ciclo `up → down → up` para verificar generación y URL. Para rotar o revocar
tokens, ejecutar `sudo demo-host tokens` por SSH con el mapa completo por stdin.
[Bootstrap y comandos del host](bootstrap/README.md)

La baja drena Compose y valida que el plan retire únicamente la VM, el
attachment y el horario de apagado. Para una retirada definitiva, tomar una
copia lógica, verificarla y revisar un plan separado y explícito de retirada
de recursos retenidos. Mantener estado remoto hasta verificar la retirada.

## Comprobación local

```powershell
terraform init -backend=false
terraform fmt -check -recursive
terraform validate
terraform test
python -m unittest -v test_demo
python bootstrap/test_bootstrap.py
```

Usar un checkout de prueba para la inicialización sin backend. Los ensayos
Terraform con proveedor simulado prueban estado y planes con cero y una VM.
[Evidencia de la ventana en AZ-900](C5-evidencia.md)
