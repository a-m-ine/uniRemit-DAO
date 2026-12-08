#!/bin/sh
set -eu
python manage.py migrate --noinput
python manage.py setup_checkpoints
if [ "${DEMO_MODE:-1}" = "1" ]; then
    python manage.py seed_demo
fi
python manage.py deploy_contract
