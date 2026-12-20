#!/bin/sh
set -eu
# Data lives in /data, which Home Assistant keeps across restarts and includes in backups.
export KELA_DATA_DIR=/data
# Temp files (uploads, SQLite temp) stay in RAM, never on disk in plaintext; refuse to start without it.
export TMPDIR=/dev/shm KELA_REQUIRE_RAM_TMP=1
# The PIN is chosen through Home Assistant (ingress), never first over the direct port.
export KELA_REQUIRE_INGRESS_SETUP=1
# Install or update the Kela integration (sidebar page and home-screen icon) in Home Assistant's
# config folder, as root and before the web app starts. It never stops the add-on from starting.
python -m kelahelper.integration_install /integration/kela /homeassistant/custom_components /data || true
umask 077
# The app runs as an unprivileged user; only /data is handed to it.
chown -R kela:kela /data
chmod 0700 /data
cd /app
exec setpriv --reuid=kela --regid=kela --init-groups --no-new-privs \
    gunicorn --bind 0.0.0.0:8099 --workers 1 --threads 4 --forwarded-allow-ips 172.30.32.2 --no-control-socket \
    "kelahelper.app:create_app_from_env()"
