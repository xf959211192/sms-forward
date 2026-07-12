#!/bin/sh
set -eu
umask 077
mkdir -p /app/data /app/logs /var/run/netns
chmod 700 /app/data /app/logs
exec gunicorn --workers 1 --threads 4 --bind 0.0.0.0:18083 \
  --config app/gunicorn.conf.py "app.app:app"
