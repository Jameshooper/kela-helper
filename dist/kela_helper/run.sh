#!/bin/sh
# Data lives in /data, which Home Assistant keeps across restarts and includes in backups.
export KELA_DATA_DIR=/data
cd /app
exec gunicorn --bind 0.0.0.0:8099 --workers 1 --threads 4 "kelahelper.app:create_app_from_env()"
