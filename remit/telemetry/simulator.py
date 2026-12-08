import uuid
from datetime import timedelta
from random import Random

import grpc
from django.conf import settings
from django.utils import timezone

from remit.models import FXRoute
from remit.telemetry import telemetry_pb2 as pb
from remit.telemetry import telemetry_pb2_grpc as rpc
from remit.telemetry.grpc_server import signature
from remit.telemetry.patterns import inject, normal_conditions

SCENARIOS = ("spread", "liquidity", "lag", "supplier", "drift")


def build_packets(routes, hours, seed, scenario=None, scenario_route=None, scheduled=False):
    rng = Random(seed)
    now = timezone.now()
    if scheduled:
        # Stable identifiers and contents make repeated seeding idempotent within the same hour.
        now = now.replace(minute=0, second=0, microsecond=0)
    for hour in reversed(range(hours)):
        at = now - timedelta(hours=hour)
        for route in routes:
            generator = Random(f"{seed}:{route.pk}:{at.isoformat()}") if scheduled else rng
            sample = normal_conditions(at, route.nominal_spread_bps, route.nominal_liquidity, generator)
            if scenario and hour == 0 and (not scenario_route or route.pk == scenario_route):
                sample = inject(sample, scenario, rng)
            packet_id = (
                uuid.uuid5(uuid.NAMESPACE_URL, f"tuniremit/history-v1/{seed}/{route.pk}/{at.isoformat()}")
                if scheduled else uuid.uuid4()
            )
            packet = pb.TelemetryPacket(
                id=str(packet_id), route=route.pk, observed_at=at.isoformat(),
                spread_bps=sample.spread_bps, liquidity_millimes=sample.liquidity_millimes,
                lag_minutes=sample.lag_minutes, unverified_draw=sample.unverified_draw,
            )
            packet.signature_hmac = signature(packet, settings.GRPC_SHARED_SECRET)
            yield packet


def stream(hours=1, seed=73, scenario=None, route_code=None, scheduled=False):
    routes = list(FXRoute.objects.filter(enabled=True).order_by("pk"))
    if route_code and not any(route.pk == route_code for route in routes):
        raise ValueError("Route FX inconnue.")
    if not routes:
        return pb.IngestAck()
    with grpc.insecure_channel(settings.GRPC_TARGET) as channel:
        api = rpc.TelemetryIngestServiceStub(channel)
        return api.StreamTelemetry(build_packets(routes, hours, seed, scenario, route_code, scheduled), timeout=65)
