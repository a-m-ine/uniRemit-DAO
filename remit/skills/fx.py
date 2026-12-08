from datetime import timedelta

from django.db.models import OuterRef, Subquery
from django.utils import timezone

from remit.domain import TELEMETRY_TTL_MINUTES, make_quote
from remit.models import FXRoute, Reading
from remit.skills.base import BaseAgentSkill


def latest_readings(routes):
    latest = Reading.objects.filter(route=OuterRef("pk")).order_by("-observed_at", "-received_at")
    ids = routes.annotate(latest_reading=Subquery(latest.values("pk")[:1])).values("latest_reading")
    return {
        row.route_id: row
        for row in Reading.objects.filter(pk__in=Subquery(ids)).select_related("anomaly")
    }


class FXCorridorOptimizerSkill(BaseAgentSkill):
    def run(self, amount_cents, corridor, excluded):
        routes = FXRoute.objects.filter(corridor=corridor, enabled=True).exclude(pk__in=excluded)
        readings = latest_readings(routes)
        options = []
        since = timezone.now() - timedelta(minutes=TELEMETRY_TTL_MINUTES)
        for route in routes:
            row = readings.get(route.code)
            if row is None or row.observed_at < since or route.fixed_fee_cents >= amount_cents:
                continue
            anomaly = getattr(row, "anomaly", None)
            quote = make_quote(amount_cents, route.fixed_fee_cents, route.mid_rate, row.spread_bps)
            options.append({
                **quote, "route": route.code, "route_name": route.name, "reading_id": str(row.pk),
                "observed_at": row.observed_at.isoformat(), "liquidity_millimes": row.liquidity_millimes,
                "severity": anomaly.severity if anomaly else "OK", "unverified_draw": row.unverified_draw,
            })
        return sorted(options, key=lambda quote: (-quote["net_millimes"], quote["route"]))
