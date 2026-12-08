import logging
from datetime import timedelta

import httpx
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from remit.models import OutboxEvent

logger = logging.getLogger(__name__)
TELEMETRY_GROUP = "telemetry"


def publish_telemetry():
    try:
        async_to_sync(get_channel_layer().group_send)(TELEMETRY_GROUP, {"type": "telemetry.changed"})
    except Exception:
        logger.exception("Publication SSE impossible. Les lectures restent enregistrées.")


def emit(kind, payload):
    return OutboxEvent.objects.create(kind=kind, payload=payload, next_attempt=timezone.now())


@transaction.atomic
def dispatch_one():
    """At-least-once delivery. The receiver uses event_id to deduplicate."""
    if not settings.N8N_ALERT_URL or not settings.N8N_SHARED_SECRET:
        return False
    # The callback can insert its FK while delivery locks the event against a second worker.
    event = (OutboxEvent.objects.select_for_update(skip_locked=True, no_key=True).filter(
        delivered_at__isnull=True, next_attempt__lte=timezone.now(),
    ).order_by("next_attempt").first())
    if event is None:
        return False
    event.attempts += 1
    try:
        response = httpx.post(settings.N8N_ALERT_URL, headers={"X-Tuniremit-Key": settings.N8N_SHARED_SECRET},
                              json={"event_id": str(event.pk), "kind": event.kind, **event.payload}, timeout=5)
        response.raise_for_status()
        if response.json().get("accepted") is not True:
            raise ValueError("Accusé n8n invalide.")
    except (httpx.HTTPError, ValueError):
        event.next_attempt = timezone.now() + timedelta(seconds=min(300, 2 ** min(event.attempts, 9)))
    else:
        event.delivered_at = timezone.now()
    event.save(update_fields=["attempts", "next_attempt", "delivered_at"])
    return True
