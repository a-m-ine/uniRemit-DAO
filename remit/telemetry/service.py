from django.db import IntegrityError, transaction

from remit.domain import EXPECTED_INVOICE_LAG_MINUTES, MAX_SPREAD_BPS, DomainError
from remit.events import emit
from remit.models import Anomaly, FXRoute, OutboxEvent, Reading
from remit.telemetry.detector import forecast_24h, rolling_zscore, score


def replay(prior, route_code, observed_at, sample):
    same_payload = (
        prior.route_id == route_code and prior.observed_at == observed_at
        and prior.spread_bps == sample.spread_bps and prior.liquidity_millimes == sample.liquidity_millimes
        and prior.lag_minutes == sample.lag_minutes and prior.unverified_draw == sample.unverified_draw
    )
    if not same_payload:
        raise DomainError("L’identifiant de lecture désigne un contenu différent.")
    return prior, False, hasattr(prior, "anomaly")


@transaction.atomic
def ingest(packet_id, route_code, observed_at, sample):
    route = FXRoute.objects.select_for_update().get(pk=route_code, enabled=True)
    prior = Reading.objects.filter(pk=packet_id).first()
    if prior:
        return replay(prior, route_code, observed_at, sample)
    historical = list(Reading.objects.filter(
        route=route, observed_at__lt=observed_at, anomaly__severity__isnull=True,
    ).order_by("-observed_at").values_list("observed_at", "spread_bps")[:400])
    isolation_score, model_flag = score(sample, route.nominal_spread_bps, route.nominal_liquidity)
    z_score = rolling_zscore(sample.spread_bps, [v for _, v in historical[:24]])
    try:
        with transaction.atomic():
            reading = Reading.objects.create(
                id=packet_id, route=route, observed_at=observed_at, spread_bps=sample.spread_bps,
                liquidity_millimes=sample.liquidity_millimes, lag_minutes=sample.lag_minutes,
                unverified_draw=sample.unverified_draw, isolation_score=isolation_score, model_flag=model_flag,
                forecast_bps=forecast_24h(observed_at, historical), rolling_z=z_score,
            )
    except IntegrityError:
        prior = Reading.objects.filter(pk=packet_id).first()
        if prior is None:
            raise
        return replay(prior, route_code, observed_at, sample)
    hard_reasons = []
    if sample.spread_bps > MAX_SPREAD_BPS:
        hard_reasons.append("Spread > 2,5 %")
    if sample.unverified_draw:
        hard_reasons.append("Tirage fournisseur non vérifié")
    reasons = list(hard_reasons)
    if model_flag:
        reasons.append("Isolation Forest au-dessus du seuil")
    if z_score is not None and abs(z_score) >= 3.5:
        reasons.append("Écart temporel du spread")
    if sample.lag_minutes > EXPECTED_INVOICE_LAG_MINUTES:
        reasons.append("Justificatif en attente depuis plus de 48 h")
    if reasons:
        anomaly = Anomaly.objects.create(
            reading=reading, severity=Anomaly.Severity.CRITICAL if hard_reasons else Anomaly.Severity.WATCH,
            reasons=reasons,
        )
        if hard_reasons:
            emit(OutboxEvent.Kind.CRITICAL, {
                "anomaly_id": anomaly.pk, "route": route_code, "severity": anomaly.severity,
                "reasons": reasons,
            })
    return reading, True, bool(reasons)
