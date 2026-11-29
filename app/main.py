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

import html
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import urllib.request

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import classifier

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ksa.intake")

DSN = os.environ.get("DATABASE_URL", "")
ORIGENES = [o.strip() for o in os.environ.get("KSA_ORIGENES", "*").split(",") if o.strip()]
MAX_CUERPO = 64 * 1024
EMAIL_VALIDO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

if not DSN:
    raise RuntimeError("falta DATABASE_URL")

# Identidad del aprobador. Todavía no hay login: se fija por entorno y se registra en `envio`.
# Cuando exista autenticación, esto pasa a ser el usuario de la sesión.
APROBADOR_ID = os.environ.get("KSA_APROBADOR_ID") or str(
    uuid.uuid5(uuid.NAMESPACE_URL, "ksa:aprobador:josef")
)
APROBADOR_NOMBRE = os.environ.get("KSA_APROBADOR_NOMBRE", "Josef")
MOTIVOS_DESCARTE = ("precio", "plazo", "competencia", "sin_respuesta", "no_encaja")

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
    """UUID v7 (RFC 9562): ordenable por tiempo, sin extensión de Postgres.

    Distribución: 48 bits de milisegundos, 4 de versión, 12 de rand_a,
    2 de variante y 62 de rand_b.
    """
    ms = int(datetime.now(timezone.utc).timestamp() * 1000) & ((1 << 48) - 1)
    rand_a = int.from_bytes(os.urandom(2), "big") & 0x0FFF
    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    b = bytearray(16)
    b[0:6] = ms.to_bytes(6, "big")
    b[6] = 0x70 | (rand_a >> 8)          # versión 7 + 4 bits altos de rand_a
    b[7] = rand_a & 0xFF
    b[8] = 0x80 | ((rand_b >> 56) & 0x3F)  # variante 10 + 6 bits altos de rand_b
    b[9:16] = (rand_b & ((1 << 56) - 1)).to_bytes(7, "big")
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


@app.get("/", response_class=HTMLResponse)
def raiz() -> str:
    """Sirve la web pública generada por KsaSoftAI/04-web/build_web.py.

    Al servirse desde el mismo origen que /intake, el formulario no necesita CORS.
    """
    indice = Path(__file__).with_name("web") / "index.html"
    if indice.exists():
        return indice.read_text(encoding="utf-8")
    return JSONResponse({"servicio": "ksa-intake", "paso": 6, "salud": "/salud",
                         "bandeja": "/bandeja", "intake": "POST /intake"})


@app.get("/bandeja", response_class=HTMLResponse)
def bandeja(request: Request) -> str:
    """Bandeja de entrada: lo que Hermes ha clasificado y espera decisión humana.

    Sin autenticación todavía: solo debe exponerse en la red privada (Tailscale).
    """
    with conexion() as conn:
        cur = conn.cursor(row_factory=dict_row)
        filas = cur.execute(
            """SELECT l.id, l.categoria, l.urgencia, l.resumen, l.estado, l.creado_en,
                      c.nombre, c.email, c.telefono
               FROM lead l JOIN contacto c ON c.id = l.contacto_id
               ORDER BY l.creado_en DESC
               LIMIT 50"""
        ).fetchall()

    color = {"alta": "#b42318", "media": "#9a6700", "baja": "#0b7a4b"}
    icono = {"alta": "🔴", "media": "🟡", "baja": "🟢"}

    def esc(v: object) -> str:
        return html.escape("" if v is None else str(v))

    opciones = "".join(f'<option value="{m}">{m}</option>' for m in MOTIVOS_DESCARTE)

    filas_html = ""
    for f in filas:
        urg = f["urgencia"] or "media"
        if f["estado"] == "nuevo":
            acciones = (
                f'<a class="boton" href="/bandeja/{f["id"]}">Revisar borrador</a> '
                f'<form method="post" action="/bandeja/{f["id"]}/descartar" class="inline">'
                f'<select name="motivo">{opciones}</select>'
                '<button class="no" type="submit">Descartar</button></form>'
            )
        else:
            acciones = f'<span class="sub">{esc(f["estado"])}</span>'
        filas_html += (
            f"<tr><td><span style='color:{color.get(urg, '#555')};font-weight:600'>"
            f"{icono.get(urg, '⚪')} {esc(urg)}</span></td>"
            f"<td>{esc(f['categoria'] or 'sin categoría')}</td>"
            f"<td>{esc(f['resumen'])}</td>"
            f"<td>{esc(f['nombre'])}<br><span class='sub'>{esc(f['email'])}"
            f"{(' · ' + esc(f['telefono'])) if f['telefono'] else ''}</span></td>"
            f"<td>{esc(f['estado'])}</td>"
            f"<td class='acciones'>{acciones}</td>"
            f"<td class='sub'>{esc(str(f['creado_en'])[:16])}</td></tr>"
        )
    if not filas_html:
        filas_html = "<tr><td colspan='7' class='vacio'>Todavía no ha entrado ningún mensaje.</td></tr>"

    aviso = request.query_params.get("ok")
    cartel = ""
    if aviso == "aprobado":
        cartel = ("<p class='ok'>Aprobado: el borrador queda guardado y el envío registrado "
                  "en <code>envio</code>, pendiente de canal.</p>")
    elif aviso == "descartado":
        cartel = "<p class='ok'>Descartado con motivo registrado en el lead.</p>"
    elif aviso:
        cartel = f"<p class='error'>{esc(aviso)}</p>"

    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bandeja · KsaSoftAI</title>
<style>
 body{{margin:0;font:15px/1.5 -apple-system,"Segoe UI",Roboto,Arial,sans-serif;background:#f6f7f9;color:#14181f}}
 header{{padding:16px 24px;background:#fff;border-bottom:1px solid #e2e6ec}}
 h1{{margin:0;font-size:20px}}
 .sub{{color:#5b6472;font-size:12px}}
 main{{max-width:1180px;margin:0 auto;padding:24px}}
 table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e6ec;border-radius:10px;overflow:hidden}}
 th{{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:#5b6472;padding:10px 14px;border-bottom:1px solid #e2e6ec;background:#fafbfc}}
 td{{padding:12px 14px;border-bottom:1px solid #e2e6ec;vertical-align:top}}
 tr:last-child td{{border-bottom:0}}
 .vacio{{text-align:center;color:#5b6472;padding:24px}}
 .inline{{display:inline}}
 button{{border:0;border-radius:6px;padding:6px 10px;font:inherit;font-size:13px;font-weight:600;color:#fff;cursor:pointer}}
 button.ok{{background:#0b7a4b}} button.no{{background:#b42318}}
 select{{font:inherit;font-size:13px;padding:5px 6px;border:1px solid #e2e6ec;border-radius:6px;background:#fff}}
 .acciones{{white-space:nowrap}}
 code{{background:#eef1f6;padding:1px 5px;border-radius:4px;font-size:12px}}
 p.ok{{background:#e3f5ec;color:#0b7a4b;padding:10px 14px;border-radius:8px}}
 p.error{{background:#fde8e6;color:#b42318;padding:10px 14px;border-radius:8px}}
</style></head>
<body>
<header><h1>Bandeja de entrada</h1>
<div class="sub">Lo que entra por el formulario, clasificado por Hermes. Nada sale sin que lo apruebes.</div></header>
<main>
{cartel}
<table>
<thead><tr><th>Urgencia</th><th>Categoría</th><th>Resumen</th><th>Contacto</th><th>Estado</th><th>Acciones</th><th>Cuándo</th></tr></thead>
<tbody>{filas_html}</tbody>
</table>
</main>
</body></html>"""


@app.post("/clasificar")
async def clasificar(request: Request):
    """Paso 3: Hermes PROPONE. No escribe en la base, solo devuelve la propuesta."""
    largo = int(request.headers.get("content-length") or 0)
    if largo > MAX_CUERPO:
        raise HTTPException(413, "cuerpo demasiado grande")
    try:
        datos = await request.json()
    except Exception:
        raise HTTPException(400, "JSON inválido")
    texto = str((datos or {}).get("texto") or "").strip()
    if not texto:
        raise HTTPException(400, "falta el texto")

    try:
        propuesta, uso = classifier.clasificar(texto)
    except Exception as exc:  # el agente falla -> se degrada a persona, con motivo
        log.error("clasificar: %s", exc)
        return JSONResponse({"ok": False, "error": str(exc), "degradar_a_humano": True},
                            status_code=502)

    log.info("clasificado: categoria=%s urgencia=%s", propuesta["categoria"], propuesta["urgencia"])
    return {"ok": True, **propuesta, "uso": uso}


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

    # Paso 3: el agente propone (no escribe en la base)
    propuesta: dict = {"categoria": None, "urgencia": "media", "resumen": None}
    clasificacion_ok = True
    try:
        propuesta, _uso = classifier.clasificar(cuerpo)
    except Exception as exc:  # noqa: BLE001 - si falla, se degrada a persona
        clasificacion_ok = False
        log.error("clasificacion fallida para %s: %s", mensaje_id, exc)

    # Paso 4: nace el lead con lo que propuso el agente
    lead_id = None
    try:
        with conexion() as conn:
            lead_id = _lead(conn, mensaje_id, contacto_id, canal, propuesta)
            conn.commit()
    except psycopg.errors.UniqueViolation:
        log.info("el mensaje %s ya tenia lead", mensaje_id)

    aviso = _avisar(nombre, email, telefono, cuerpo, propuesta, lead_id)

    log.info("mensaje %s de %s -> lead %s (%s/%s)", mensaje_id, email, lead_id,
             propuesta.get("categoria"), propuesta.get("urgencia"))
    return JSONResponse(
        {"ok": True, "duplicado": False, "mensaje_id": str(mensaje_id),
         "contacto_id": str(contacto_id), "lead_id": str(lead_id) if lead_id else None,
         "clasificacion": propuesta, "clasificacion_ok": clasificacion_ok, "aviso": aviso},
        status_code=201,
    )


@app.get("/bandeja/{lead_id}", response_class=HTMLResponse)
def detalle(lead_id: uuid.UUID) -> str:
    """Ficha del lead con el borrador de respuesta para revisar y editar antes de aprobar."""
    with conexion() as conn:
        cur = conn.cursor(row_factory=dict_row)
        f = cur.execute(
            """SELECT l.id, l.estado, l.categoria, l.urgencia, l.resumen,
                      c.nombre, c.email, c.telefono, m.texto AS original, m.canal
               FROM lead l
               JOIN contacto c ON c.id = l.contacto_id
               JOIN mensaje m ON m.id = l.mensaje_id
               WHERE l.id = %s""",
            (lead_id,),
        ).fetchone()

    if not f:
        raise HTTPException(404, "ese lead no existe")

    def esc(v: object) -> str:
        return html.escape("" if v is None else str(v))

    opciones = "".join(f'<option value="{m}">{m}</option>' for m in MOTIVOS_DESCARTE)
    aviso = ""
    if f["estado"] == "nuevo":
        try:
            borrador = classifier.redactar_borrador(f["original"], f, f["nombre"])
        except Exception as exc:  # noqa: BLE001
            log.error("no se pudo redactar el borrador: %s", exc)
            borrador = ""
            aviso = ("<p class='error'>No se pudo redactar automáticamente. "
                     "Escribe tú la respuesta y apruébala.</p>")
        acciones = f"""
<form method="post" action="/bandeja/{f['id']}/aprobar">
  <label for="borrador">Borrador de respuesta (editable)</label>
  <textarea id="borrador" name="borrador" rows="12">{esc(borrador)}</textarea>
  <p class="nota">Se guarda tal cual como mensaje de salida y queda registrado en
  <code>envio</code> con quién lo aprueba. Todavía no se envía: falta el canal de salida.</p>
  <button class="ok" type="submit">Aprobar y guardar</button>
</form>
<form method="post" action="/bandeja/{f['id']}/descartar" class="fila">
  <select name="motivo">{opciones}</select>
  <button class="no" type="submit">Descartar</button>
</form>"""
    else:
        aviso = (f"<p class='ok'>Este lead ya está en estado <strong>{esc(f['estado'])}</strong>. "
                 "No se aprueba dos veces.</p>")
        acciones = ""

    urg = f["urgencia"] or "media"
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lead · KsaSoftAI</title>
<style>
 body{{margin:0;font:15px/1.5 -apple-system,"Segoe UI",Roboto,Arial,sans-serif;background:#f6f7f9;color:#14181f}}
 header{{padding:16px 24px;background:#fff;border-bottom:1px solid #e2e6ec}}
 h1{{margin:0;font-size:20px}} h2{{font-size:15px;margin:0 0 8px}}
 .sub{{color:#5b6472;font-size:12px}}
 main{{max-width:900px;margin:0 auto;padding:24px}}
 .tarjeta{{background:#fff;border:1px solid #e2e6ec;border-radius:10px;padding:18px;margin-bottom:16px}}
 blockquote{{margin:0;padding:12px 14px;background:#fafbfc;border-left:3px solid #e2e6ec;white-space:pre-wrap}}
 label{{display:block;font-size:13px;font-weight:600;margin-bottom:6px}}
 textarea{{width:100%;box-sizing:border-box;font:14px/1.5 ui-monospace,Consolas,monospace;padding:12px;border:1px solid #e2e6ec;border-radius:8px;resize:vertical}}
 button{{border:0;border-radius:6px;padding:9px 14px;font:inherit;font-weight:600;color:#fff;cursor:pointer}}
 button.ok{{background:#0b7a4b}} button.no{{background:#b42318}}
 .fila{{margin-top:14px;display:flex;gap:10px;align-items:center}}
 select{{font:inherit;padding:7px 8px;border:1px solid #e2e6ec;border-radius:6px;background:#fff}}
 .nota{{color:#5b6472;font-size:12px}}
 code{{background:#eef1f6;padding:1px 5px;border-radius:4px;font-size:12px}}
 p.ok{{background:#e3f5ec;color:#0b7a4b;padding:10px 14px;border-radius:8px}}
 p.error{{background:#fde8e6;color:#b42318;padding:10px 14px;border-radius:8px}}
 a{{color:#1f5eff}}
</style></head>
<body>
<header><h1>{esc(f['nombre'])} <span class="sub">· lead {esc(str(f['id'])[:8])}</span></h1></header>
<main>
<p><a href="/bandeja">← volver a la bandeja</a></p>
{aviso}
<div class="tarjeta">
  <h2>Mensaje original</h2>
  <blockquote>{esc(f['original'])}</blockquote>
  <p class="nota">Clasificación: {esc(f['categoria'] or 'sin categoría')} ·
  urgencia {esc(urg)} · {esc(f['email'])}{(' · ' + esc(f['telefono'])) if f['telefono'] else ''}</p>
</div>
<div class="tarjeta">
  <h2>Decisión</h2>
  {acciones}
</div>
</main>
</body></html>"""


@app.post("/bandeja/{lead_id}/aprobar")
async def aprobar(lead_id: uuid.UUID, request: Request):
    """Compuerta: un humano aprueba. Se guarda el texto editado y se registra el envío."""
    datos = await request.form()
    borrador = str(datos.get("borrador") or "").strip()

    with conexion() as conn:
        cur = conn.cursor(row_factory=dict_row)
        fila = cur.execute(
            """SELECT l.id, l.estado, l.categoria, l.urgencia, l.resumen, l.contacto_id,
                      c.nombre, c.email, m.texto AS original
               FROM lead l
               JOIN contacto c ON c.id = l.contacto_id
               JOIN mensaje m ON m.id = l.mensaje_id
               WHERE l.id = %s""",
            (lead_id,),
        ).fetchone()

    if not fila:
        raise HTTPException(404, "ese lead no existe")
    if fila["estado"] not in ("nuevo", "calificado"):
        raise HTTPException(409, f"el lead está en estado {fila['estado']}: no se aprueba otra vez")

    if not borrador:
        try:
            borrador = classifier.redactar_borrador(fila["original"], fila, fila["nombre"])
        except Exception as exc:  # noqa: BLE001 - degradar a persona, nunca a silencio
            log.error("no se pudo redactar el borrador: %s", exc)
            return RedirectResponse("/bandeja?ok=error+al+redactar+el+borrador", status_code=303)

    if len(borrador) < 20:
        raise HTTPException(400, "el borrador es demasiado corto para aprobarlo")

    salida_id = uuid7()
    with conexion() as conn:
        conn.execute(
            """INSERT INTO mensaje (id, canal, direccion, contacto_id, texto)
               VALUES (%s, 'email', 'salida', %s, %s)""",
            (salida_id, fila["contacto_id"], borrador),
        )
        conn.execute(
            """INSERT INTO envio (mensaje_id, destinatario, canal, aprobado_por,
                                  aprobado_en, exito, error)
               VALUES (%s, %s, 'email', %s, now(), false, %s)""",
            (salida_id, fila["email"], APROBADOR_ID,
             "pendiente de envío: no hay canal de salida configurado"),
        )
        conn.execute(
            "UPDATE lead SET estado = 'calificado' WHERE id = %s AND estado IN ('nuevo','calificado')",
            (lead_id,),
        )
        conn.commit()

    log.info("lead %s aprobado por %s; borrador %s en cola", lead_id, APROBADOR_NOMBRE, salida_id)
    return RedirectResponse("/bandeja?ok=aprobado", status_code=303)


@app.post("/bandeja/{lead_id}/descartar")
async def descartar(lead_id: uuid.UUID, request: Request):
    datos = await request.form()
    motivo = str(datos.get("motivo") or "").strip()
    if motivo not in MOTIVOS_DESCARTE:
        raise HTTPException(400, "motivo de descarte no válido")

    with conexion() as conn:
        filas = conn.execute(
            """UPDATE lead SET estado = 'descartado', motivo_descarte = %s
               WHERE id = %s AND estado IN ('nuevo','calificado')""",
            (motivo, lead_id),
        ).rowcount
        conn.commit()

    if not filas:
        raise HTTPException(409, "ese lead no está pendiente de decisión")
    log.info("lead %s descartado (%s)", lead_id, motivo)
    return RedirectResponse("/bandeja?ok=descartado", status_code=303)


def _lead(conn: psycopg.Connection, mensaje_id: uuid.UUID, contacto_id: uuid.UUID,
          canal: str, propuesta: dict) -> uuid.UUID:
    nuevo = uuid7()
    conn.execute(
        """INSERT INTO lead (id, mensaje_id, contacto_id, origen, categoria, urgencia, resumen)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (nuevo, mensaje_id, contacto_id, canal,
         propuesta.get("categoria"), propuesta.get("urgencia") or "media",
         propuesta.get("resumen")),
    )
    return nuevo


def _avisar(nombre: str, email: str, telefono: str | None, cuerpo: str,
            propuesta: dict, lead_id: uuid.UUID | None) -> dict:
    """Aviso al dueño por Telegram. Si no está configurado, se dice y no se finge."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return {"enviado": False, "motivo": "Telegram sin configurar"}
    if lead_id is None:
        return {"enviado": False, "motivo": "sin lead que avisar"}

    icono = {"alta": "🔴", "media": "🟡", "baja": "🟢"}.get(propuesta.get("urgencia"), "⚪")
    categoria = propuesta.get("categoria") or "sin categoria"
    resumen = propuesta.get("resumen") or cuerpo[:180]

    partes = [
        f"{icono} Nuevo lead · {categoria} · urgencia {propuesta.get('urgencia')}",
        "",
        resumen,
        "",
        f"{nombre}",
        email,
    ]
    if telefono:
        partes.append(telefono)
    partes += ["", f"lead_id: {lead_id}"]

    carga = {"chat_id": chat, "text": "\n".join(partes), "disable_web_page_preview": True}
    peticion = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps(carga).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(peticion, timeout=15) as r:
            datos = json.load(r)
        return {"enviado": bool(datos.get("ok")), "motivo": None if datos.get("ok") else datos}
    except Exception as exc:  # noqa: BLE001
        log.error("no se pudo avisar por Telegram: %s", exc)
        return {"enviado": False, "motivo": str(exc)}


def _contacto(conn: psycopg.Connection, nombre: str, email: str | None,
              telefono: str | None, canal: str) -> uuid.UUID:
    fila = conn.execute(
        """SELECT id FROM contacto
           WHERE (%(email)s::text IS NOT NULL AND email = %(email)s::text)
              OR (%(telefono)s::text IS NOT NULL AND telefono = %(telefono)s::text)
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
            "SELECT id FROM mensaje WHERE canal = %s AND canal_msg_id IS NOT DISTINCT FROM %s::text",
            (canal, canal_msg_id),
        ).fetchone()
        return str(fila[0]) if fila else None
