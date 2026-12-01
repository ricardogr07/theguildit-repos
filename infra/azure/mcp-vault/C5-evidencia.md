# Evidencia de la primera ventana en Azure

El ensayo se hizo en AZ-900, East US. El estado de Terraform quedó en un
contenedor de Azure Storage privado con autenticación Entra.

- La familia Basv2 devolvió cuota cero en East US. La familia BS tenía cuota,
  pero el catálogo marcó `Standard_B2s` como no disponible para la suscripción.
  La familia DASv4 ofreció 10 vCPU disponibles y Azure admitió
  `Standard_D2as_v4`. La VM tiene 2 vCPU y 8 GiB.
- Azure confirmó la VM en ejecución y un horario diario de apagado habilitado
  a las 07:00 UTC. La VM montó el disco persistente E2 en `/srv/guildit-demo`
  antes de iniciar Docker. PostgreSQL y Qdrant alcanzaron estado sano.
- Se verificó HTTPS desde fuera de Azure con CA pública y el SDK de MCP.
  `search_notes`, `search_semantic` y `read_note` usaron la nota sintética
  `demo.md`. Se observaron `401` con credencial ausente o inválida,
  `403` con origen ajeno y `429` con `Retry-After: 37` segundos.
  El segundo token siguió funcionando.
- Se ejecutó `up → down → up`. Azure registró cero VMs después de la bajada.
  Tras el segundo arranque, cambió la identidad de la VM. Se conservaron la
  IPv4, el DNS, el disco y el UUID del sistema de archivos. Continuó activa
  la generación `8007f060c2357684aedfe4c59243607722c314a70c2fee9c290428e3987ae08c`.
  El endpoint volvió a responder por HTTPS con la IP reservada.
- En la VM nueva se revocó el primer token. Recibió `401` y el segundo
  conservó `200`. Se restauró la configuración con ambos tokens.
- Se importaron «PostgreSQL» de Wikipedia en español (39 fragmentos),
  «Information retrieval» en inglés (37 fragmentos) y el commit público
  `03f06ccc247db55cd1e7e38236fdc47b8ae0c650` del repositorio (54 documentos
  y 1083 fragmentos). Desde MCP se leyeron las notas y se cotejaron sus
  enlaces a las dos revisiones y al blob de `README.md` con el SHA fijado.
  Tras la carga, cada artículo quedó en primer lugar en su consulta
  semántica de prueba. Azure confirmó el horario de apagado de la VM nueva.
- Los planes simulados y las comprobaciones locales quedaron en
  `tests/lifecycle.tftest.hcl`, `test_demo.py` y
  `bootstrap/test_bootstrap.py`. Las tarifas y la proyección operativa están
  en el [runbook](README.md).

El ciclo de persistencia usó la fixture pública de C4. Las tres fuentes
públicas se importaron después de verificar el ciclo. La proyección de
8,83 USD incluye 31 horas de VM y reserva margen dentro de 10 USD. El
coste real requiere el reporte posterior de facturación de Azure.
