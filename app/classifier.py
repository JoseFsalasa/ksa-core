"""Clasificador PROPONE (Paso 3 del PLAN).

Lee un mensaje y devuelve {categoria, urgencia, resumen} en JSON estricto.
No escribe en la base: solo propone. Si no está seguro, devuelve null.

Habla con el bridge de Hermes (OpenAI-compatible) que corre en el host y que ya
tiene configurado el proveedor de DeepSeek.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

HERMES_URL = os.environ.get(
    "HERMES_URL", "http://host.docker.internal:5000/v1/chat/completions"
)
MODELO = os.environ.get("HERMES_MODEL", "deepseek-chat")
TIEMPO_MAX = float(os.environ.get("HERMES_TIMEOUT", "45"))

CATEGORIAS = {
    "diagnostico": "quiere saber qué hacer antes de decidir: auditoría, mapa de procesos, análisis",
    "implantacion": "quiere poner en marcha un sistema o software concreto (ERP, CRM, portal, migración)",
    "automatizacion": "quiere agentes, IA o flujos que hagan trabajo repetitivo",
    "formacion": "quiere capacitar a su equipo en una herramienta o proceso",
    "soporte": "algo no funciona, hay una incidencia o necesita atención sobre lo que ya tiene",
    "consultoria_hora": "decisión puntual o consejo acotado, sin proyecto (elegir herramienta, revisar algo)",
}
URGENCIAS = ("baja", "media", "alta")

PROMPT = """Eres el clasificador de KsaSoftAI, una consultora tecnológica para pymes.
Recibes UN mensaje de alguien que escribe a la empresa. Devuelves SOLO un objeto JSON.

Campos:
- "categoria": una de estas claves, o null si ninguna encaja.
{listado}
- "urgencia": "baja", "media" o "alta", con esta regla operativa:
  · "alta": hay daño en curso (no puede operar, pierde dinero, conciliación rota, cliente
    enfadado) O una fecha límite a 60 días o menos O un plazo ya vencido.
  · "media": petición concreta, sin daño en curso y sin fecha límite próxima.
  · "baja": solo explora, compara o pide información; no hay decisión tomada ni prisa.
    Un proveedor que nos vende también es baja.

Cómo distinguir "media" de "baja" (esto es lo que más se falla):
- Si pide presupuesto, propuesta, una sesión, o pregunta si algo es posible PARA HACERLO,
  es al menos "media", aunque lo formule como pregunta ("¿cuánto costaría…?", "¿es posible…?").
- Es "baja" solo si no pide trabajo ni muestra intención de contratar: información genérica,
  comparar herramientas por su cuenta, o un proveedor que nos vende.
- Si dice explícitamente que no quiere proyecto ("solo una opinión", "no quiero proyecto"),
  es "baja" aunque pida una opinión.
- "resumen": máximo 200 caracteres, en español, con lo que pide y para qué. Sin inventar datos.

Reglas que no se negocian:
1. Si el mensaje no da información suficiente, "categoria": null. No adivines.
2. Si es una queja sobre un trabajo en curso o un proveedor ofreciéndonos algo, "categoria": null.
   La urgencia sí se evalúa: una queja puede ser alta.
3. No inventes importes, fechas, nombres ni tecnologías que no aparezcan.
4. Si hay varios temas, elige el principal (el que justifica la llamada).
5. Responde únicamente el JSON, sin texto alrededor.

Ejemplo de salida válida:
{{"categoria": "soporte", "urgencia": "alta", "resumen": "No puede facturar desde esta mañana por un error del sistema."}}
"""


def _prompt() -> str:
    listado = "\n".join(f'  · "{k}": {v}' for k, v in CATEGORIAS.items())
    return PROMPT.format(listado=listado)


def _limpiar_resumen(valor: object) -> str | None:
    if not isinstance(valor, str):
        return None
    limpio = " ".join(valor.split())
    return limpio[:200] or None


def normalizar(contenido: str) -> dict:
    """Convierte la respuesta del modelo en algo seguro, sin confiar en ella."""
    datos: object = None
    try:
        datos = json.loads(contenido)
    except ValueError:
        # el modelo a veces envuelve el JSON en texto o en ```json
        encontrado = re.search(r"\{.*\}", contenido, re.DOTALL)
        if encontrado:
            try:
                datos = json.loads(encontrado.group(0))
            except ValueError:
                datos = None
    if not isinstance(datos, dict):
        return {"categoria": None, "urgencia": "media", "resumen": None, "valido": False}

    categoria = datos.get("categoria")
    categoria = categoria if isinstance(categoria, str) and categoria in CATEGORIAS else None

    urgencia = datos.get("urgencia")
    urgencia = urgencia if isinstance(urgencia, str) and urgencia in URGENCIAS else "media"

    return {
        "categoria": categoria,
        "urgencia": urgencia,
        "resumen": _limpiar_resumen(datos.get("resumen")),
        "valido": True,
    }


PROMPT_BORRADOR = """Eres el asistente de KsaSoftAI, una consultora tecnológica para pymes.
Redactas un BORRADOR de respuesta al mensaje que ha enviado una persona. Nunca se envía sin
que un humano lo apruebe.

Reglas:
- Máximo 120 palabras, en español de España, tono profesional y cercano.
- Agradece el mensaje y demuestra que lo has entendido (menciona lo que pide, sin copiarlo entero).
- Propón el siguiente paso: una llamada de 20 minutos para entender el caso.
- NO inventes precios, plazos, fechas ni datos. Si no está en el mensaje, no lo pongas.
- No prometas nada que no esté en el mensaje.
- Firma como "Equipo KsaSoftAI".
- Devuelve solo el texto de la respuesta, sin asunto ni comentarios.
"""


def redactar_borrador(texto: str, clasificacion: dict, nombre: str) -> str:
    """Paso 5: borrador de respuesta. Igual que el clasificador, solo propone."""
    if not texto or not texto.strip():
        raise ValueError("texto vacío")

    contexto = (
        f"Persona: {nombre}\n"
        f"Categoría detectada: {clasificacion.get('categoria') or 'sin categoría'}\n"
        f"Urgencia: {clasificacion.get('urgencia') or 'media'}\n"
        f"Resumen: {clasificacion.get('resumen') or ''}\n\n"
        f"Mensaje original:\n{texto.strip()[:4000]}"
    )
    carga = {
        "model": MODELO,
        "temperature": 0.3,
        "max_tokens": 500,
        "messages": [
            {"role": "system", "content": PROMPT_BORRADOR},
            {"role": "user", "content": contexto},
        ],
    }
    peticion = urllib.request.Request(
        HERMES_URL,
        data=json.dumps(carga).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(peticion, timeout=TIEMPO_MAX) as respuesta:
        datos = json.load(respuesta)
    contenido = datos["choices"][0]["message"]["content"]
    return contenido.strip()[:2000]


def clasificar(texto: str) -> tuple[dict, dict]:
    if not texto or not texto.strip():
        raise ValueError("texto vacío")

    carga = {
        "model": MODELO,
        "temperature": 0,
        "max_tokens": 300,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _prompt()},
            {"role": "user", "content": texto.strip()[:6000]},
        ],
    }
    peticion = urllib.request.Request(
        HERMES_URL,
        data=json.dumps(carga).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(peticion, timeout=TIEMPO_MAX) as respuesta:
            datos = json.load(respuesta)
    except urllib.error.HTTPError as exc:
        detalle = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"el bridge respondió {exc.code}: {detalle}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"no se pudo hablar con el bridge: {exc}") from exc

    try:
        contenido = datos["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("respuesta del bridge con forma inesperada") from exc

    resultado = normalizar(contenido)
    resultado["modelo"] = datos.get("model") or MODELO
    return resultado, datos.get("usage") or {}
