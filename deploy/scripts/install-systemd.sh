#!/usr/bin/env bash
# Install / upgrade on Debian/Ubuntu:  sudo deploy/scripts/install-systemd.sh
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)"; exit 1; }
id kintel >/dev/null 2>&1 || useradd --system --user-group --home-dir /var/lib/kintel --shell /usr/sbin/nologin kintel
install -d -o kintel -g kintel -m 0750 /var/lib/kintel
install -d -m 0700 /etc/kintel
python3 -m venv /opt/kintel/venv
/opt/kintel/venv/bin/pip install --quiet --upgrade pip
/opt/kintel/venv/bin/pip install --quiet "$REPO"
( cd "$REPO/web" && npm ci --no-audit --no-fund && npm run build )
rm -rf /opt/kintel/web && mkdir -p /opt/kintel/web && cp -r "$REPO/web/dist" /opt/kintel/web/dist
if [ ! -f /etc/kintel/kintel.env ]; then
  install -m 0600 "$REPO/.env.example" /etc/kintel/kintel.env
  cat >> /etc/kintel/kintel.env <<EOT

# --- systemd install paths
DATABASE_URL=sqlite+aiosqlite:////var/lib/kintel/kintel.db
KINTEL_DATA_DIR=/var/lib/kintel
KINTEL_WEB_DIST=/opt/kintel/web/dist
EOT
fi
install -m 0644 "$REPO"/deploy/systemd/kintel-*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now kintel-worker.service kintel-api.service
systemctl restart kintel-worker.service kintel-api.service
echo "Dashboard: http://127.0.0.1:8100  ·  logs: journalctl -u kintel-worker -f"
