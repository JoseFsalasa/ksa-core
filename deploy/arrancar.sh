#!/usr/bin/env bash
# Arranque reproducible de la base del producto en el OptiPlex.
#   ./deploy/arrancar.sh            crea .env si falta, levanta y aplica migraciones
#   ./deploy/arrancar.sh --estado   solo muestra el estado
#
# No toca el sandbox. No publica puertos. La contraseña se genera aquí y solo vive en .env.
set -euo pipefail

AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAIZ="$(dirname "$AQUI")"
ENV="$AQUI/.env"
COMPOSE=(docker compose --env-file "$ENV" -f "$AQUI/docker-compose.yml")

cd "$AQUI"
chmod +x "$AQUI/arrancar.sh" "$RAIZ/app/verificar_intake.sh" 2>/dev/null || true

if [ "${1:-}" = "--estado" ]; then
  "${COMPOSE[@]}" ps
  exit 0
fi

if [ ! -f "$ENV" ]; then
  echo "generando $ENV"
  umask 077
  cat > "$ENV" <<EOF
POSTGRES_DB=ksasoft
POSTGRES_USER=ksa
POSTGRES_PASSWORD=$(openssl rand -hex 24)
TZ=Europe/Madrid
EOF
  echo "contraseña generada (24 bytes) y guardada en deploy/.env — no se versiona"
fi

echo "levantando postgres"
"${COMPOSE[@]}" up -d

echo "esperando a que responda"
for i in $(seq 1 30); do
  if docker exec ksa-postgres pg_isready -U ksa -d ksasoft >/dev/null 2>&1; then
    echo "postgres listo"
    break
  fi
  sleep 2
done

if [ "$(docker exec ksa-postgres psql -U ksa -d ksasoft -tAc \
      "SELECT to_regclass('public.lead') IS NOT NULL")" = "t" ]; then
  echo "el esquema ya estaba aplicado"
else
  echo "aplicando db/migrations/001_inicial.sql"
  docker exec -i ksa-postgres psql -U ksa -d ksasoft -v ON_ERROR_STOP=1 -q -f - \
    < "$RAIZ/db/migrations/001_inicial.sql"
fi

echo "verificando"
docker exec -i ksa-postgres psql -U ksa -d ksasoft -v ON_ERROR_STOP=1 -f - \
  < "$RAIZ/db/verificar_001.sql"

echo "levantando app"
"${COMPOSE[@]}" up -d --build app

echo "esperando a /salud"
for i in $(seq 1 45); do
  if curl -fsS -m 2 http://127.0.0.1:8080/salud >/dev/null 2>&1; then
    echo "app lista en http://127.0.0.1:8080"
    break
  fi
  sleep 2
done
