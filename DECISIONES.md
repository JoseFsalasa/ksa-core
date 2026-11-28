# DECISIONES · ksa-core

Formato: decisión · fecha · motivo. Si algo se revierte, se añade una línea nueva; no se borra.

---

## D-001 · Base limpia, sin heredar el prototipo
**2026-11-28** · `PLAN.md` lo exige: "lo que existe hoy es especificación y referencia, no
cimientos". El prototipo `KsaSoftAI/05-nucleo` (SQLite, 12 entidades, CRM con propuestas) queda
como **referencia de flujo**, no se despliega ni se copia.

## D-002 · Postgres, base `ksasoft` separada del sandbox
**2026-11-28** · El PLAN fija el Postgres del OptiPlex. Se crea la base `ksasoft` en el mismo
contenedor que `sandbox-pymes` pero como base independiente: cero riesgo de mezclar demo y producto.
El `sandbox` no se toca.

## D-003 · Cuatro tablas, ni una más, hasta cerrar el corte vertical
**2026-11-28** · `contacto`, `mensaje`, `lead`, `envio`. Todo lo demás (`cliente`, `propuesta`,
`expediente`, `tarifa`…) espera a la fase 2. Consecuencia asumida: `contacto.cliente_id` y
`lead.cliente_id` quedan como `uuid` **sin FK** hasta que exista `cliente`; se añadirá la
restricción en la migración `002` cuando la tabla exista, no antes.

## D-004 · Las reglas se ponen en la base, no solo en el código
**2026-11-28** · Disparadores para: no borrar, texto inmutable, `envio` inmutable, y CHECK para
descarte con motivo. Motivo: el código cambia y el agente escribe; la base es la última línea.
Coste: un `DELETE` de mantenimiento exige desactivar el disparador a propósito, y eso se nota.

## D-005 · Las tres decisiones del diccionario, resueltas
**2026-11-28** · `DICCIONARIO-DATOS.md` v1 ya las responde y se aplican tal cual:
1. Contacto sin nombre → `"Sin identificar"` (el campo es `NOT NULL`).
2. Urgencia por defecto → `media`.
3. `score` se mantiene: `int` 0–100, nullable, "nunca decide solo".

## D-006 · `uuid` v7 generado por la aplicación
**2026-11-28** · El diccionario pide v7 (ordenable por tiempo). Postgres 15 no trae `uuidv7()`,
así que lo genera la aplicación; `gen_random_uuid()` queda como red de seguridad para inserciones
manuales. No se instala una extensión por esto.

## D-007 · El prototipo de hoy no se tira, pero no manda
**2026-11-28** · `05-nucleo` demostró la cadena P1 (lead → propuesta → aprobación → auditoría) con
13 pruebas. Se conserva como referencia para el paso 5 (compuertas) y para no re-discutir el flujo.
Nada de su código entra en `ksa-core`.
