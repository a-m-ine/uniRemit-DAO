import hashlib
import hmac
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import grpc
from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from remit.domain import DomainError
from remit.events import publish_telemetry
from remit.models import FXRoute, Reading
from remit.telemetry import telemetry_pb2 as pb
from remit.telemetry import telemetry_pb2_grpc as rpc
from remit.telemetry.patterns import Sample
from remit.telemetry.service import ingest


def signature(packet, secret):
    unsigned = pb.TelemetryPacket()
    unsigned.CopyFrom(packet)
    unsigned.ClearField("signature_hmac")
    return hmac.new(secret.encode(), unsigned.SerializeToString(deterministic=True), hashlib.sha256).hexdigest()


class TelemetryServer(rpc.TelemetryIngestServiceServicer):
    def StreamTelemetry(self, request_iterator, context):
        close_old_connections()
        accepted = duplicates = anomalies = 0
        try:
            for i, packet in enumerate(request_iterator):
                if i >= 1_000:
                    context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "1 000 lectures maximum par lot.")
                secret = settings.GRPC_SHARED_SECRET
                if not secret or not hmac.compare_digest(signature(packet, secret), packet.signature_hmac):
                    context.abort(grpc.StatusCode.UNAUTHENTICATED, "Signature de télémétrie invalide.")
                try:
                    at = parse_datetime(packet.observed_at)
                    packet_id = uuid.UUID(packet.id)
                except (ValueError, OverflowError):
                    context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Identifiant ou horodatage invalide.")
                if (
                    not at or timezone.is_naive(at) or at > timezone.now() + timedelta(minutes=5)
                    or at < timezone.now() - timedelta(days=31)
                    or packet.spread_bps > 10_000 or packet.liquidity_millimes > 10**13
                    or packet.lag_minutes > 100_000
                ):
                    context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Lecture hors bornes.")
                packet_sample = Sample(packet.spread_bps, packet.liquidity_millimes,
                                       packet.lag_minutes, packet.unverified_draw)
                try:
                    _, is_new, anomaly = ingest(packet_id, packet.route, at, packet_sample)
                except FXRoute.DoesNotExist:
                    context.abort(grpc.StatusCode.NOT_FOUND, "Route FX inconnue.")
                except DomainError as error:
                    context.abort(grpc.StatusCode.ALREADY_EXISTS, str(error))
                accepted += int(is_new)
                duplicates += int(not is_new)
                anomalies += int(is_new and anomaly)
            return pb.IngestAck(accepted_count=accepted, duplicate_count=duplicates, anomaly_count=anomalies)
        finally:
            if accepted:
                publish_telemetry()
            close_old_connections()

    def EvaluateNodeAnomaly(self, request, context):
        secret = settings.GRPC_SHARED_SECRET
        metadata = dict(context.invocation_metadata())
        token = metadata.get("x-tuniremit-key", "")
        if not secret or not hmac.compare_digest(secret, token):
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "Service non autorisé.")
        close_old_connections()
        try:
            reading = (Reading.objects.filter(route_id=request.route).select_related("anomaly")
                       .order_by("-observed_at", "-received_at").first())
            if reading is None:
                context.abort(grpc.StatusCode.NOT_FOUND, "Aucune lecture pour cette route.")
            anomaly = getattr(reading, "anomaly", None)
            return pb.EvaluateResponse(packet_id=str(reading.pk), isolation_score=reading.isolation_score,
                                       severity=anomaly.severity if anomaly else "OK",
                                       reasons=anomaly.reasons if anomaly else [])
        finally:
            close_old_connections()


def create_server(address):
    server = grpc.server(ThreadPoolExecutor(max_workers=5),
                         options=[("grpc.max_receive_message_length", 8192)])
    rpc.add_TelemetryIngestServiceServicer_to_server(TelemetryServer(), server)
    port = server.add_insecure_port(address)
    return server, port
