#!/usr/bin/env bash
# Apunta el relay al calendario de Apple (iCloud) y valida con UN PROPFIND.
#
# Ejecutar como root en atlas-hub:
#   sudo bash set-icloud-env.sh
#
# No guarda nada si la validación falla. No imprime la contraseña.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "ejecuta con sudo" >&2; exit 1; }
ENV=/opt/atlas/repo/.env
[ -f "$ENV" ] || { echo "no existe $ENV" >&2; exit 1; }

read -r -p "Apple ID: " APPLE_ID
read -r -s -p "Contraseña de aplicación de iCloud: " APPLE_PASS
echo
APPLE_ID=$(printf '%s' "$APPLE_ID" | tr -d '\r\n\033')
APPLE_PASS=$(printf '%s' "$APPLE_PASS" | tr -d '\r\n\033')
APPLE_ID=${APPLE_ID#\[200~}; APPLE_ID=${APPLE_ID%\[201~}
APPLE_PASS=${APPLE_PASS#\[200~}; APPLE_PASS=${APPLE_PASS%\[201~}
[ -n "$APPLE_ID" ] && [ -n "$APPLE_PASS" ] || {
  echo "Apple ID o contraseña vacíos" >&2; exit 1; }

echo "== validando credenciales (una sola petición) =="
code=$(curl -s -o /dev/null -w '%{http_code}' \
  -u "${APPLE_ID}:${APPLE_PASS}" -X PROPFIND -H 'Depth: 0' \
  'https://caldav.icloud.com/' || true)
if [ "$code" != "207" ]; then
  echo "ERROR: iCloud respondió HTTP $code (se esperaba 207)." >&2
  echo "No se ha guardado nada." >&2
  exit 1
fi
echo "credenciales OK"

tmp=$(mktemp)
grep -vE '^(CALDAV_URL|CALDAV_USERNAME|CALDAV_APP_PASSWORD|CALDAV_EDIT_CALENDARS)=' \
  "$ENV" > "$tmp" || true
{
  echo "CALDAV_URL=https://caldav.icloud.com"
  echo "CALDAV_USERNAME=${APPLE_ID}"
  echo "CALDAV_APP_PASSWORD=${APPLE_PASS}"
  echo "CALDAV_EDIT_CALENDARS=Exámenes,Eventos,Horario,Deberes"
} >> "$tmp"
install -m 600 -o atlas -g atlas "$tmp" "$ENV"
rm -f "$tmp"

systemctl restart atlas-relay
sleep 3
systemctl is-active atlas-relay
curl -s -m 5 "http://$(hostname -I | awk '{print $1}'):8765/v1/health"
echo
