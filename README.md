# ksa-core

Núcleo del producto KsaSoftAI. Se construye **desde cero** según `PLAN.md` del vault
(`ksa-docs`): base limpia, corte vertical, una cosa a la vez.

> Lo que existe en `KsaSoftAI/05-nucleo` es un **prototipo de validación** (SQLite, 12 entidades).
> No se hereda: sirve para comprobar el flujo, no como cimiento. Ver `DECISIONES.md`.

## Estado

| Paso del PLAN | Estado | Verificación |
|---|---|---|
| 1 · Base de datos (`ksasoft`, 4 tablas) | ✅ 28 nov 2026 | `db/verificar_001.sql` → 9 comprobaciones |
| 2 · `/intake` | ⬜ siguiente | un `curl` deja una fila en `mensaje` |
| 3 · Hermes PROPONE | ⬜ | 10 mensajes reales, ≥ 9 bien |
| 4 · Lead + aviso Telegram | ⬜ | llega el aviso |
| 5 · Aprobación y respuesta | ⬜ | sin aprobación no sale |
| 6 · La web apunta al intake | ⬜ | formulario → ciclo completo |

## Estructura

```
ksa-core/
  db/
    migrations/001_inicial.sql   esquema (contacto, mensaje, lead, envio) + disparadores
    verificar_001.sql            pruebas del esquema dentro de una transacción con ROLLBACK
  INTENCION.md                   para qué existe esto y para quién
  DECISIONES.md                  decisiones cerradas, con motivo
```

## Aplicar el esquema

La base vive en el Postgres del OptiPlex (`ksasoft`, contenedor `sbx-postgres`),
separada del sandbox.

```bash
# desde el OptiPlex
docker exec -i sbx-postgres psql -U "$POSTGRES_USER" -d ksasoft \
  -v ON_ERROR_STOP=1 -f - < db/migrations/001_inicial.sql
```

## Verificar el esquema

```bash
docker exec -i sbx-postgres psql -U "$POSTGRES_USER" -d ksasoft \
  -v ON_ERROR_STOP=1 -f - < db/verificar_001.sql
```

Debe imprimir `OK 1` … `OK 9`. Todo ocurre dentro de `BEGIN … ROLLBACK`: no deja datos.
Si alguna prueba no encuentra el error que espera, el script aborta con un mensaje `FALLO n`.

## Reglas que la base hace cumplir sola

- `(canal, canal_msg_id)` único → un reintento del canal no duplica el mensaje.
- `DELETE` bloqueado en `contacto`, `mensaje` y `lead` → nada se borra, se archiva.
- `mensaje.texto` inmutable → la interpretación va en `intencion`, no reescribiendo.
- `envio` no se actualiza ni se borra → es auditoría.
- `aprobado_por` obligatorio en `envio` → sin persona que apruebe, no hay salida.
- `lead` en `descartado` sin `motivo_descarte` → rechazado.

## Pendiente antes de escribir código de aplicación

- Token del bot de Telegram (BotFather) — desbloquea los pasos 4 y 5.
- Remoto privado de git — hoy el repo vive en una sola máquina.
