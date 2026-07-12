#!/bin/sh
set -eu
umask 077
mkdir -p /app/data /app/logs /var/run/netns
chmod 700 /app/data /app/logs
exec gunicorn --config app/gunicorn.conf.py "app.app:app"
