#!/bin/sh
set -eu
folder=/home/node/.n8n
version="$folder/.tuniremit-workflows-v1"
if [ ! -f "$version" ]; then
    n8n import:workflow --input=/opt/tuniremit/alert.json
    n8n import:workflow --input=/opt/tuniremit/intent.json
    n8n publish:workflow --id=tuniremitAlertG12
    n8n publish:workflow --id=tuniremitIntentG12
    touch "$version"
fi
exec n8n start
