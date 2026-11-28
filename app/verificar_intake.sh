#!/usr/bin/env bash
# Verificación del Paso 2 del PLAN: /intake.
#   ./app/verificar_intake.sh [http://127.0.0.1:8080]
# Comprueba salud, alta real, idempotencia, validaciones y que la base quedó como se espera.
set -uo pipefail

BASE="${1:-http://127.0.0.1:8080}"
FALLOS=0
VERDE=$'\033[32m'; ROJO=$'\033[31m'; GRIS=$'\033[90m'; FIN=$'\033[0m'

ok()   { echo "  ${VERDE}OK   ${FIN} $1${GRIS}  ${2:-}${FIN}"; }
fallo(){ echo "  ${ROJO}FALLO${FIN} $1${GRIS}  ${2:-}${FIN}"; FALLOS=$((FALLOS+1)); }

# extrae un campo de un JSON sin depender de jq
campo() { python3 -c 'import json,sys;print(json.load(sys.stdin).get(sys.argv[1],""))' "$1" 2>/dev/null; }

echo "Verificando $BASE"

cuerpo=$(curl -sS -m 5 "$BASE/salud" || echo '{}')
[ "$(echo "$cuerpo" | campo ok)" = "True" ] && ok "/salud" "$cuerpo" || fallo "/salud" "$cuerpo"

MARCA="prueba-$(date +%s)"

# 1 · alta válida
resp=$(curl -sS -m 5 -w '\n%{http_code}' -X POST "$BASE/intake" \
  -H 'Content-Type: application/json' \
  -d "{\"nombre\":\"Marta Ruiz\",\"email\":\"marta@prueba.es\",\"telefono\":\"600111222\",
       \"mensaje\":\"Necesitamos implantar un sistema y llevar el proyecto.\",
       \"consent\":true,\"canal\":\"web\",\"canal_msg_id\":\"$MARCA\"}")
codigo=$(echo "$resp" | tail -1); json=$(echo "$resp" | head -n -1)
[ "$codigo" = "201" ] && ok "alta válida" "$codigo" || fallo "alta válida" "$codigo $json"
mensaje_id=$(echo "$json" | campo mensaje_id)
[ -n "$mensaje_id" ] && ok "devuelve mensaje_id" "$mensaje_id" || fallo "devuelve mensaje_id"

# 2 · reintento del mismo canal: no duplica
resp=$(curl -sS -m 5 -w '\n%{http_code}' -X POST "$BASE/intake" \
  -H 'Content-Type: application/json' \
  -d "{\"nombre\":\"Marta Ruiz\",\"email\":\"marta@prueba.es\",
       \"mensaje\":\"Reintento del mismo mensaje.\",\"consent\":true,
       \"canal\":\"web\",\"canal_msg_id\":\"$MARCA\"}")
codigo=$(echo "$resp" | tail -1); json=$(echo "$resp" | head -n -1)
[ "$codigo" = "200" ] && [ "$(echo "$json" | campo duplicado)" = "True" ] \
  && ok "idempotencia por canal_msg_id" "$codigo" || fallo "idempotencia" "$codigo $json"

# 3 · validaciones
for caso in \
  'sin consentimiento|{"nombre":"X","email":"x@y.es","mensaje":"hola","consent":false}' \
  'sin mensaje|{"nombre":"X","email":"x@y.es","consent":true}' \
  'email inválido|{"nombre":"X","email":"no-es-email","mensaje":"hola","consent":true}'
do
  nombre="${caso%%|*}"; datos="${caso#*|}"
  codigo=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' -X POST "$BASE/intake" \
    -H 'Content-Type: application/json' -d "$datos")
  [ "$codigo" = "400" ] && ok "rechaza $nombre" "$codigo" || fallo "rechaza $nombre" "$codigo"
done

# 4 · honeypot: responde bien pero no guarda
codigo=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' -X POST "$BASE/intake" \
  -H 'Content-Type: application/json' \
  -d '{"nombre":"Bot","email":"bot@spam.es","mensaje":"comprar","consent":true,"hp":"relleno"}')
[ "$codigo" = "202" ] && ok "honeypot" "$codigo" || fallo "honeypot" "$codigo"

# 5 · la base tiene exactamente un mensaje para esa marca
n=$(docker exec ksa-postgres psql -U ksa -d ksasoft -tAc \
  "SELECT count(*) FROM mensaje WHERE canal_msg_id = '$MARCA'")
[ "$n" = "1" ] && ok "una sola fila en mensaje" "$n" || fallo "filas en mensaje" "$n"

# 6 · contacto creado una sola vez
n=$(docker exec ksa-postgres psql -U ksa -d ksasoft -tAc \
  "SELECT count(*) FROM contacto WHERE email = 'marta@prueba.es'")
[ "$n" = "1" ] && ok "un solo contacto para el email" "$n" || fallo "contactos" "$n"

# 7 · el mensaje guardado conserva el texto crudo
texto=$(docker exec ksa-postgres psql -U ksa -d ksasoft -tAc \
  "SELECT texto FROM mensaje WHERE canal_msg_id = '$MARCA'")
[ "$texto" = "Necesitamos implantar un sistema y llevar el proyecto." ] \
  && ok "texto crudo guardado" || fallo "texto crudo" "$texto"

echo
if [ "$FALLOS" -eq 0 ]; then
  echo "${VERDE}Paso 2 verificado${FIN}"
  exit 0
fi
echo "${ROJO}$FALLOS comprobación(es) fallida(s)${FIN}"
exit 1
