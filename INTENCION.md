# INTENCION · ksa-core

## Para qué existe

Guardar y mover el trabajo real de una pyme —un mensaje que llega, un lead que nace, una
respuesta que sale— sobre una sola base de datos, de forma que **una persona pueda aprobar
cada salida** y todo quede registrado.

## Para quién

1. **El dueño de KsaSoftAI** (primero): su propia consultora es el banco de pruebas permanente.
2. **El primer cliente real**: una pyme que recibe mensajes por varios canales y pierde trabajo
   por no tenerlos en un sitio.

## Qué NO es

- No es el sandbox (`sandbox-pymes`): ese es demo y nunca se convierte en producto.
- No es un CRM completo: el corte vertical son cuatro tablas y un flujo.
- No es Hermes: Hermes es el trabajador que lee y propone; este repo es donde está la verdad.
- No es multi-cliente: se implanta por cliente hasta que la métrica de implantación diga otra cosa.

## Cómo se sabe que funciona

| Nivel | Prueba |
|---|---|
| Esquema | `verificar_001.sql` en verde |
| Intake | un `curl` con el formulario deja una fila en `mensaje` |
| Agente | 10 mensajes reales, al menos 9 clasificados bien; lo que no sabe va a `null` |
| Producto | un envío sin `aprobado_por` no existe |
