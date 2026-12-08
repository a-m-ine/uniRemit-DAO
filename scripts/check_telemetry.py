"""Verify real protobuf streaming, signing, replay, and unary anomaly reads."""
from pathlib import Path
import os
import sys
import uuid

import django
import grpc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings
from django.utils import timezone

from remit.telemetry import telemetry_pb2 as pb, telemetry_pb2_grpc as rpc
from remit.telemetry.grpc_server import signature


def expect_status(callback, status):
    try:
        callback()
    except grpc.RpcError as error:
        assert error.code() == status, error.code()
    else:
        raise AssertionError(f"{status} attendu.")


def main():
    packet = pb.TelemetryPacket(
        id=str(uuid.uuid4()), route="fr-classic", observed_at=timezone.now().isoformat(),
        spread_bps=342, liquidity_millimes=43_000_000, lag_minutes=622,
    )
    with grpc.insecure_channel(settings.GRPC_TARGET) as channel:
        api = rpc.TelemetryIngestServiceStub(channel)
        expect_status(lambda: api.StreamTelemetry(iter([packet]), timeout=10), grpc.StatusCode.UNAUTHENTICATED)
        packet.signature_hmac = signature(packet, settings.GRPC_SHARED_SECRET)
        initial = api.StreamTelemetry(iter([packet]), timeout=10)
        assert (initial.accepted_count, initial.anomaly_count) == (1, 1)
        replay = api.StreamTelemetry(iter([packet]), timeout=10)
        assert (replay.accepted_count, replay.duplicate_count) == (0, 1)
        packet.spread_bps += 1
        packet.signature_hmac = signature(packet, settings.GRPC_SHARED_SECRET)
        expect_status(lambda: api.StreamTelemetry(iter([packet]), timeout=10), grpc.StatusCode.ALREADY_EXISTS)
        query = pb.EvaluateRequest(route=packet.route)
        expect_status(lambda: api.EvaluateNodeAnomaly(query, timeout=10), grpc.StatusCode.UNAUTHENTICATED)
        response = api.EvaluateNodeAnomaly(
            query, timeout=10, metadata=[("x-tuniremit-key", settings.GRPC_SHARED_SECRET)],
        )
        assert response.packet_id == packet.id and response.severity == "CRITICAL"
        assert any("2,5" in reason for reason in response.reasons)
    print("OK gRPC · signatures, rejeu, conflit d’identifiant et appel unaire.")


if __name__ == "__main__":
    main()
