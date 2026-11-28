"""ksa-core · app de intake (Paso 2 del PLAN).

Un solo trabajo: recibir un mensaje del formulario y guardarlo como `mensaje`, creando el
`contacto` si no existe. Todavía NO crea lead ni llama al agente: eso son los pasos 3 y 4.

Reglas que respeta:
  · todo entra como `mensaje` antes que nada
  · idempotencia por (canal, canal_msg_id): el reintento de un canal no duplica
  · el texto se guarda crudo; la interpretación va luego en `intencion`
  · si falta un dato, se guarda NULL; no se inventa
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from datetime import datetime, timezone

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ksa.intake")

DSN = os.environ.get("DATABASE_URL", "")
ORIGENES = [o.strip() for o in os.environ.get("KSA_ORIGENES", "*").split(",") if o.strip()]
MAX_CUERPO = 64 * 1024
EMAIL_VALIDO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

if not DSN:
    raise RuntimeError("falta DATABASE_URL")

app = FastAPI(title="KsaSoftAI intake", version="0.1.0", docs_url=None, redoc_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENES,
    allow_methods=["POST", "GET", "OPTIONS"],
    allow_headers=["Content-Type"],
)


# --------------------------------------------------------------------------
# utilidades
# --------------------------------------------------------------------------
def uuid7() -> uuid.UUID:
    """UUID v7 (RFC 9562): ordenable por tiempo, sin extensión de Postgres."""
    ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    azar = int.from_bytes(os.urandom(10), "big")
    b = bytearray(16)
    b[0:6] = ms.to_bytes(6, "big")
    b[6] = 0x70 | ((azar >> 76) & 0x0F)
    b[7] = (azar >> 68) & 0xFF
    b[8] = 0x80 | ((azar >> 62) & 0x3F)
    b[9:16] = (azar & ((1 << 62) - 1)).to_bytes(8, "big")
    return uuid.UUID(bytes=bytes(b))


def texto(valor: object, limite: int = 4000) -> str | None:
    if valor is None:
        return None
    limpio = str(valor).strip()
    return limpio[:limite] or None


def normalizar_telefono(valor: object) -> str | None:
    """E.164 o NULL. Si no cumple, no se guarda a medias."""
    crudo = texto(valor, 32)
    if not crudo:
        return None
    solo = re.sub(r"[^\d+]", "", crudo)
    if solo.startswith("00"):
        solo = "+" + solo[2:]
    if not solo.startswith("+"):
        return None
    if re.fullmatch(r"\+[1-9][0-9]{6,14}", solo):
        return solo
    return None


def conexion() -> psycopg.Connection:
    return psycopg.connect(DSN, connect_timeout=5, autocommit=False)


# --------------------------------------------------------------------------
# rutas
# --------------------------------------------------------------------------
@app.get("/salud")
def salud() -> dict:
    try:
        with conexion() as conn:
            conn.execute("SELECT 1")
        return {"ok": True, "db": True, "hora": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    except Exception as exc:  # noqa: BLE001 - queremos ver el motivo, no ocultarlo
        log.error("salud: base caida: %s", exc)
        return JSONResponse({"ok": False, "db": False, "error": str(exc)}, status_code=503)


@app.get("/")
def raiz() -> dict:
    return {"servicio": "ksa-intake", "paso": 2, "salud": "/salud", "intake": "POST /intake"}


@app.post("/intake")
async def intake(request: Request):
    largo = int(request.headers.get("content-length") or 0)
    if largo > MAX_CUERPO:
        raise HTTPException(413, "cuerpo demasiado grande")

    try:
        datos = await request.json()
    except Exception:
        raise HTTPException(400, "JSON inválido")
    if not isinstance(datos, dict):
        raise HTTPException(400, "se esperaba un objeto JSON")

    # honeypot: solo lo rellenan los bots. Se responde bien y no se guarda nada.
    if texto(datos.get("hp")):
        log.info("entrada descartada por honeypot")
        return JSONResponse({"ok": True}, status_code=202)

    nombre = texto(datos.get("nombre"), 200) or "Sin identificar"
    email = (texto(datos.get("email"), 320) or "").lower() or None
    telefono = normalizar_telefono(datos.get("telefono"))
    cuerpo = texto(datos.get("mensaje"), 8000)
    consentimiento = str(datos.get("consent", "")).lower() in ("true", "1", "on", "si", "sí", "yes")
    canal = texto(datos.get("canal"), 20) or "web"

    if not cuerpo:
        raise HTTPException(400, "falta el mensaje")
    if not email:
        raise HTTPException(400, "falta el email")
    if not EMAIL_VALIDO.match(email):
        raise HTTPException(400, "email inválido")
    if not consentimiento:
        raise HTTPException(400, "falta el consentimiento")
    if email is None and telefono is None:
        raise HTTPException(400, "hace falta email o teléfono")

    canal_msg_id = texto(datos.get("canal_msg_id"), 200)

    try:
        with conexion() as conn:
            contacto_id = _contacto(conn, nombre, email, telefono, canal)
            mensaje_id = _mensaje(conn, canal, canal_msg_id, contacto_id, cuerpo,
                                  datos.get("adjuntos") or [])
            conn.commit()
    except psycopg.errors.UniqueViolation:
        existente = _mensaje_existente(canal, canal_msg_id)
        log.info("duplicado por canal_msg_id: %s", canal_msg_id)
        return JSONResponse({"ok": True, "duplicado": True, "mensaje_id": existente}, status_code=200)

    log.info("mensaje %s de %s", mensaje_id, email)
    return JSONResponse(
        {"ok": True, "duplicado": False, "mensaje_id": str(mensaje_id),
         "contacto_id": str(contacto_id)},
        status_code=201,
    )


def _contacto(conn: psycopg.Connection, nombre: str, email: str | None,
              telefono: str | None, canal: str) -> uuid.UUID:
    fila = conn.execute(
        """SELECT id FROM contacto
           WHERE (%(email)s IS NOT NULL AND email = %(email)s)
              OR (%(telefono)s IS NOT NULL AND telefono = %(telefono)s)
           ORDER BY creado_en
           LIMIT 1""",
        {"email": email, "telefono": telefono},
    ).fetchone()
    if fila:
        return fila[0]

    nuevo = uuid7()
    conn.execute(
        """INSERT INTO contacto (id, nombre, email, telefono, canal, verificado)
           VALUES (%s, %s, %s, %s, %s, false)""",
        (nuevo, nombre, email, telefono, canal),
    )
    return nuevo


def _mensaje(conn: psycopg.Connection, canal: str, canal_msg_id: str | None,
             contacto_id: uuid.UUID, cuerpo: str, adjuntos: object) -> uuid.UUID:
    nuevo = uuid7()
    conn.execute(
        """INSERT INTO mensaje (id, canal, canal_msg_id, direccion, contacto_id, texto, adjuntos)
           VALUES (%s, %s, %s, 'entrada', %s, %s, %s)""",
        (nuevo, canal, canal_msg_id, contacto_id, cuerpo, psycopg.types.json.Jsonb(adjuntos)),
    )
    return nuevo


def _mensaje_existente(canal: str, canal_msg_id: str | None) -> str | None:
    with conexion() as conn:
        fila = conn.execute(
            "SELECT id FROM mensaje WHERE canal = %s AND canal_msg_id IS NOT DISTINCT FROM %s",
            (canal, canal_msg_id),
        ).fetchone()
        return str(fila[0]) if fila else None
