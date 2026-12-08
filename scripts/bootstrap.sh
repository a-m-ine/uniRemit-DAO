#!/bin/sh
set -eu
if [ "${DEMO_MODE:-1}" = "1" ]; then
    python manage.py simulate --hours 36 --bootstrap
    python manage.py simulate
fi
