#!/bin/sh
set -euo pipefail

python manage.py migrate --noinput
exec gunicorn --bind 0.0.0.0:8001 spt_labeler_web.wsgi:application
