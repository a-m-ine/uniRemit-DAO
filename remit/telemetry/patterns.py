"""Synthetic hourly conditions. Labels are exposed solely for the evaluation."""
import math
from dataclasses import dataclass, replace
from datetime import timedelta, timezone
from random import Random


@dataclass(frozen=True)
class Sample:
    spread_bps: int
    liquidity_millimes: int
    lag_minutes: int
    unverified_draw: bool = False


def normal_conditions(at, nominal_spread, nominal_liquidity, rng):
    hour = at.astimezone(timezone(timedelta(hours=1))).hour
    morning = math.sin(2 * math.pi * (hour - 6) / 24)
    weekend = at.weekday() >= 5
    return Sample(
        max(10, round(nominal_spread + 5 * morning + 3 * weekend + rng.gauss(0, 3.4))),
        max(1, int(nominal_liquidity * (0.90 + 0.11 * morning - 0.06 * weekend + rng.gauss(0, 0.035)))),
        max(0, round(550 + 240 * (1 - morning) + 170 * weekend + rng.gauss(0, 170))),
    )


def inject(sample, kind, rng):
    if kind == "spread":
        return replace(sample, spread_bps=rng.randint(265, 430))
    if kind == "liquidity":
        return replace(sample, liquidity_millimes=int(sample.liquidity_millimes * rng.uniform(0.07, 0.27)))
    if kind == "lag":
        return replace(sample, lag_minutes=rng.randint(2_000, 4_200))
    if kind == "supplier":
        return replace(sample, unverified_draw=True)
    if kind == "drift":
        return replace(
            sample, spread_bps=sample.spread_bps + rng.randint(6, 15),
            lag_minutes=sample.lag_minutes + rng.randint(250, 520),
        )
    raise ValueError(f"Scénario inconnu : {kind}")


def evaluation_samples(start, count, seed, anomalies=False):
    rng = Random(seed)
    for i in range(count):
        at = start + timedelta(hours=i)
        spread, liquidity = rng.choice([(45, 45_000_000), (62, 66_000_000), (50, 57_000_000)])
        sample = normal_conditions(at, spread, liquidity, rng)
        label = None
        if anomalies and rng.random() < 0.16:
            label = rng.choice(["spread", "liquidity", "lag", "supplier", "drift"])
            sample = inject(sample, label, rng)
        yield at, sample, spread, liquidity, label
