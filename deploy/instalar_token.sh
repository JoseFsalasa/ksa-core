#!/usr/bin/env bash
# Instala el token de Telegram leyendolo de /tmp/ksa_tok (nunca por argumentos).
set -euo pipefail
f="$HOME/ksa-core/deploy/.env"
tmp="/tmp/ksa_tok"
if [ ! -s "$tmp" ]; then echo "ERROR: no hay token en $tmp"; exit 1; fi
tok=$(tr -d '\r\n ' < "$tmp")
rm -f "$tmp"
if ! printf '%s' "$tok" | grep -Eq '^[0-9]{6,}:[A-Za-z0-9_-]{30,}$'; then
  echo "ERROR: formato invalido (longitud ${#tok})"
  exit 2
fi
sed -i '/^TELEGRAM_BOT_TOKEN=/d' "$f"
printf 'TELEGRAM_BOT_TOKEN=%s\n' "$tok" >> "$f"
chmod 600 "$f"
echo "guardado: ${#tok} caracteres"