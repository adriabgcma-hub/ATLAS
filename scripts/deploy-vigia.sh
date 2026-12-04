#!/usr/bin/env bash
# Instala atlas-vigia.service en atlas-hub.
#
# Requiere que el repo desplegado ya tenga los ficheros nuevos:
#   ./scripts/deploy-relay.sh
# Después pide la contraseña de adria_admin (sudo interactivo) para instalar la
# unidad, crear el buzón y la configuración, y activar el servicio.
#
# Uso (desde la raíz del repo):
#   ./scripts/deploy-vigia.sh
#   ATLAS_DEPLOY_HOST=atlas-hub ./scripts/deploy-vigia.sh

set -euo pipefail

DEPLOY_HOST="${ATLAS_DEPLOY_HOST:-atlas-hub}"
REMOTE="adria_admin@${DEPLOY_HOST}"
RELAY_REPO="/opt/atlas/repo"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

cd "$REPO_ROOT"

[ -f deploy/server/atlas-vigia.service ] || {
  echo "⚠️  Falta deploy/server/atlas-vigia.service"; exit 1; }

if ! ssh -o BatchMode=yes "$REMOTE" \
    "test -f $RELAY_REPO/server/atlas_vigia.py"; then
  echo "⚠️  El repo desplegado no tiene atlas_vigia.py."
  echo "   Despliega primero: ./scripts/deploy-relay.sh"
  exit 1
fi

# El journal se lee por el grupo systemd-journal (Debian); si no existe, adm.
GROUP=$(ssh -o BatchMode=yes "$REMOTE" \
  'getent group systemd-journal >/dev/null && echo systemd-journal || echo adm')
echo "→ Grupo de journal: $GROUP"

echo "→ Copiando unidad a $REMOTE:/tmp..."
scp -q deploy/server/atlas-vigia.service "$REMOTE:/tmp/"

echo "→ Instalando y activando (pedirá la contraseña de adria_admin)..."
ssh -t "$REMOTE" "
  set -e
  sudo install -m 644 -o root -g root /tmp/atlas-vigia.service /etc/systemd/system/
  rm -f /tmp/atlas-vigia.service
  sudo sed -i 's/^SupplementaryGroups=.*/SupplementaryGroups=$GROUP/' \
    /etc/systemd/system/atlas-vigia.service
  sudo install -d -o atlas -g atlas -m 700 $RELAY_REPO/temp/vigia-inbox
  if [ ! -f /opt/atlas/vigia.json ]; then
    sudo install -m 600 -o atlas -g atlas \
      $RELAY_REPO/deploy/server/vigia.example.json /opt/atlas/vigia.json
  fi
  sudo systemctl daemon-reload
  sudo systemctl enable --now atlas-vigia.service
  sleep 2
  systemctl is-active atlas-vigia.service
  sudo -u atlas /usr/bin/python3 $RELAY_REPO/server/atlas_vigia.py --self-test
  echo '--- estado ---'
  systemctl status atlas-vigia.service --no-pager --lines=8 || true
"

echo "✅ Vigía instalada. Logs: ssh $REMOTE \"journalctl -u atlas-vigia -f\""
