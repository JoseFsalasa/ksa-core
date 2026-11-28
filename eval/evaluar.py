"""Evalúa el clasificador contra los 10 casos del PLAN (paso 3).

  python3 eval/evaluar.py [http://127.0.0.1:8080]

Criterio del PLAN: 10 mensajes reales, al menos 9 bien. Aquí "bien" = categoria y
urgencia correctas. El resumen se comprueba aparte (no vacío y <= 200 caracteres).
Sale con código 0 si se alcanza el umbral.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
CASOS = Path(__file__).with_name("mensajes-10.json")
VERDE, ROJO, GRIS, FIN = "\033[32m", "\033[31m", "\033[90m", "\033[0m"


def clasificar(texto: str) -> dict:
    peticion = urllib.request.Request(
        BASE + "/clasificar",
        data=json.dumps({"texto": texto}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(peticion, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"HTTP {exc.code}: {exc.read().decode()[:200]}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def main() -> int:
    casos = json.loads(CASOS.read_text(encoding="utf-8"))
    aciertos = 0
    resumen_ok = 0
    tokens = 0
    filas = []

    print(f"Evaluando {len(casos)} casos contra {BASE}\n")
    for caso in casos:
        esperado = caso["esperado"]
        resultado = clasificar(caso["texto"])
        if not resultado.get("ok"):
            filas.append((caso["id"], "ERROR", str(resultado.get("error"))[:80], None, None))
            continue
        tokens += (resultado.get("uso") or {}).get("total_tokens", 0) or 0
        cat_ok = resultado.get("categoria") == esperado["categoria"]
        urg_ok = resultado.get("urgencia") == esperado["urgencia"]
        resumen = resultado.get("resumen") or ""
        bien_resumen = 0 < len(resumen) <= 200
        if bien_resumen:
            resumen_ok += 1
        if cat_ok and urg_ok:
            aciertos += 1
        filas.append((caso["id"],
                      "OK " if (cat_ok and urg_ok) else "MAL",
                      f"{resultado.get('categoria')}/{resultado.get('urgencia')}",
                      f"{esperado['categoria']}/{esperado['urgencia']}",
                      resumen[:70]))

    for cid, marca, obtenido, esperado, resumen in filas:
        color = VERDE if marca.startswith("OK") else ROJO
        print(f"{color}{marca}{FIN} {cid}  obtenido: {obtenido:<28} esperado: {esperado}")
        if resumen:
            print(f"     {GRIS}{resumen}{FIN}")

    print()
    print(f"Categoría + urgencia correctas: {aciertos}/{len(casos)}")
    print(f"Resúmenes válidos (0<len<=200): {resumen_ok}/{len(casos)}")
    print(f"Tokens usados: {tokens}")
    if aciertos >= 9 and resumen_ok == len(casos):
        print(f"\n{VERDE}Paso 3 superado{FIN}")
        return 0
    print(f"\n{ROJO}Paso 3 NO superado{FIN} (hacen falta 9/10 y todos los resúmenes válidos)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
