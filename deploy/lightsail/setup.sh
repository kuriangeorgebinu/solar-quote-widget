#!/usr/bin/env bash
# Prepares a fresh Ubuntu 24.04 Lightsail instance. Run on the instance, not on kb-pc:
#   sudo ./setup.sh api.example.ca
# It creates no AWS resources and spends nothing. Safe to run again.
set -euo pipefail
domain="${1:?usage: setup.sh API_DOMAIN}"
[[ "$domain" =~ ^[a-z0-9.-]+$ ]] || { echo "bad domain" >&2; exit 1; }
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="https://github.com/kuriangeorgebinu/solar-quote-widget"

apt-get update
apt-get install -y nginx postgresql python3-venv git certbot python3-certbot-nginx unattended-upgrades

# 1 GB of swap, so a busy moment on a 2 GB instance slows down instead of failing
if [[ ! -f /swapfile ]]; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Two system users match two Postgres roles, so login is by socket and there are no database passwords
getent group sqw >/dev/null || groupadd --system sqw
for user in sqw_app sqw_owner; do
  id "$user" &>/dev/null || useradd --system --gid sqw --shell /usr/sbin/nologin "$user"
  sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = '$user'" | grep -q 1 \
    || sudo -u postgres psql -c "CREATE ROLE $user LOGIN"
done
sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname = 'sqw'" | grep -q 1 \
  || sudo -u postgres createdb --owner sqw_owner sqw

mkdir -p /opt/sqw /etc/sqw /var/backups/sqw
chown sqw_owner:sqw /var/backups/sqw && chmod 750 /var/backups/sqw
[[ -d /opt/sqw/current/.git ]] || git clone "$repo" /opt/sqw/current
git -C /opt/sqw/current pull --ff-only
[[ -d /opt/sqw/venv ]] || python3 -m venv /opt/sqw/venv
/opt/sqw/venv/bin/pip install --upgrade -e /opt/sqw/current/backend

if [[ ! -f /etc/sqw/api.env ]]; then
  key="$(/opt/sqw/venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
  install -m 640 -o root -g sqw /dev/null /etc/sqw/api.env
  cat > /etc/sqw/api.env <<ENV
APP_ENV=production
DATABASE_URL=postgresql:///sqw?host=/var/run/postgresql
SECRET_KEY=$key
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
INBOUND_SMS_SECRET=
ALLOWED_ORIGINS=
ENV
fi

cat > /usr/local/bin/sqw <<'CLI'
#!/usr/bin/env bash
# Operator command, e.g. `sudo sqw approve-rule ON-2026.11.1 --by "Kurian"`
cd /opt/sqw/current/backend
exec sudo -u sqw_owner bash -c 'set -a; . /etc/sqw/api.env; set +a; export OWNER_DATABASE_URL="postgresql:///sqw?host=/var/run/postgresql"; exec /opt/sqw/venv/bin/python -m app.cli "$@"' sqw "$@"
CLI
chmod 755 /usr/local/bin/sqw
sqw migrate
sqw publish-rules

cat > /etc/cron.daily/sqw-backup <<'CRON'
#!/bin/sh
set -e
umask 027
sudo -u sqw_owner sh -c 'umask 027; pg_dump --format=custom sqw > "/var/backups/sqw/$(date +%F).dump"'
find /var/backups/sqw -name '*.dump' -mtime +14 -delete
CRON
chmod 755 /etc/cron.daily/sqw-backup

install -m 644 "$here/sqw-api.service" "$here/sqw-worker.service" /etc/systemd/system/
if [[ ! -f /etc/nginx/sites-available/sqw ]]; then   # certbot edits this file, so never overwrite it
  sed "s/API_DOMAIN/$domain/" "$here/nginx.conf" > /etc/nginx/sites-available/sqw
fi
ln -sf /etc/nginx/sites-available/sqw /etc/nginx/sites-enabled/sqw
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl daemon-reload
systemctl enable sqw-api sqw-worker nginx
systemctl restart sqw-api sqw-worker
systemctl reload-or-restart nginx
sleep 3
curl --fail --silent --show-error http://127.0.0.1:8000/healthz && echo
echo "Next: point $domain at this instance, then run: certbot --nginx -d $domain"
