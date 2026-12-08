"""Exercise the PostgreSQL outbox against a local HTTP receiver before n8n is enabled."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from threading import Thread
import uuid

import django
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings
from django.test import override_settings

from remit.events import dispatch_one, emit
from remit.models import BoundaryNotification, OutboxEvent


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:3000")
    config = parser.parse_args()
    ids = []

    class Relay(BaseHTTPRequestHandler):
        def do_POST(self):
            event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ids.append(event["event_id"])
            response = httpx.post(
                config.url + "/api/v1/webhooks/notification/",
                headers={"X-Tuniremit-Key": self.headers["X-Tuniremit-Key"]},
                json={"event_id": event["event_id"], "message": "Notification de vérification"},
                timeout=4,
            )
            self.send_response(response.status_code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(response.content)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Relay) as relay:
        worker = Thread(target=relay.serve_forever)
        worker.start()
        try:
            port = relay.server_port
            with override_settings(N8N_ALERT_URL=f"http://127.0.0.1:{port}/webhook/test"):
                emit(OutboxEvent.Kind.CRITICAL, {"route": "fr-coop", "reasons": ["Test de l’outbox"]})
                assert dispatch_one(), "L’événement de vérification n’a pas été pris en charge."
        finally:
            relay.shutdown()
            worker.join()
    event = OutboxEvent.objects.get(pk=ids[0])
    assert event.delivered_at is not None, "L’acquittement de la notification doit parvenir avant le délai."
    assert BoundaryNotification.objects.filter(event=event).count() == 1
    same = httpx.post(config.url + "/api/v1/webhooks/notification/",
                      headers={"X-Tuniremit-Key": settings.N8N_SHARED_SECRET},
                      json={"event_id": str(event.pk), "message": "Rejeu"}, timeout=6)
    assert same.status_code == 200 and BoundaryNotification.objects.filter(event=event).count() == 1
    payload = {"username": "diaspora", "text": "Investir 75 euros à Kasserine depuis la France",
               "request_key": str(uuid.uuid4())}
    rejected = httpx.post(config.url + "/api/v1/webhooks/intent/", json=payload, timeout=10)
    assert rejected.status_code == 403
    inbound = httpx.post(config.url + "/api/v1/webhooks/intent/", json=payload, timeout=30,
                         headers={"X-Tuniremit-Key": settings.WEBHOOK_SECRET})
    assert inbound.status_code == 201 and inbound.json()["status"] == "PROPOSED", inbound.text
    print("OK webhooks · outbox PostgreSQL, acquittement HTTP, déduplication et entrée signée.")


if __name__ == "__main__":
    main()
