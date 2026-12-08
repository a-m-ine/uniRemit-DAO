"""Train the estimator, calibrate on an independent period and evaluate chronologically."""
import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from statistics import fmean, pstdev

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support

from remit.telemetry.patterns import evaluation_samples

BASE_DATE = datetime(2026, 1, 5, tzinfo=timezone.utc)
CALIBRATION_DATE = BASE_DATE + timedelta(days=60)
TEST_DATE = CALIBRATION_DATE + timedelta(days=21)
MODEL_NAME = "Isolation Forest"
FEATURES = ["Écart au spread nominal", "Ratio de liquidité", "Retard en heures", "Tirage non vérifié"]


def vector(sample, nominal_spread, nominal_liquidity):
    return [
        sample.spread_bps - nominal_spread,
        math.log1p(sample.liquidity_millimes / nominal_liquidity),
        sample.lag_minutes / 60,
        int(sample.unverified_draw),
    ]


@lru_cache(maxsize=1)
def fitted_detector():
    train = [vector(sample, spread, liquidity)
             for _, sample, spread, liquidity, _ in evaluation_samples(BASE_DATE, 1_440, 73)]
    calibration = [vector(sample, spread, liquidity)
                   for _, sample, spread, liquidity, _ in evaluation_samples(CALIBRATION_DATE, 504, 191)]
    model = IsolationForest(n_estimators=128, max_samples=256, random_state=61, n_jobs=1)
    model.fit(train)
    threshold = float(np.quantile(-model.score_samples(calibration), 0.97))
    return model, threshold


def score(sample, nominal_spread, nominal_liquidity):
    model, threshold = fitted_detector()
    anomaly_score = float(-model.score_samples([vector(sample, nominal_spread, nominal_liquidity)])[0])
    return anomaly_score, anomaly_score >= threshold


def rolling_zscore(value, history):
    if len(history) < 8:
        return None
    return round((value - fmean(history)) / max(pstdev(history), 2), 3)


def forecast_24h(when, history):
    """Forecast the same local hour tomorrow using recent observations from that hour."""
    target = (when + timedelta(hours=24)).astimezone(timezone(timedelta(hours=1))).hour
    same_hour = [v for at, v in history if at.astimezone(timezone(timedelta(hours=1))).hour == target]
    values = same_hour or [v for _, v in history[:8]]
    return round(fmean(values), 2) if values else None


@lru_cache(maxsize=1)
def evaluate():
    model, threshold = fitted_detector()
    cases = list(evaluation_samples(TEST_DATE, 720, 408, anomalies=True))
    labels = [label is not None for _, _, _, _, label in cases]
    scores = -model.score_samples([vector(sample, spread, liquidity) for _, sample, spread, liquidity, _ in cases])
    predictions = scores >= threshold
    precision, recall, f1, _ = precision_recall_fscore_support(
        labels, predictions, average="binary", zero_division=0,
    )
    tn, fp, fn, tp = confusion_matrix(labels, predictions, labels=[False, True]).ravel()
    station_history = []
    forecast_errors = []
    for at, sample, spread, _, label in cases:
        if spread != 45 or label:
            continue
        cutoff = at - timedelta(hours=24)
        past = [(date, value) for date, value in reversed(station_history) if date <= cutoff]
        comparable = [(date, value) for date, value in past if date.hour == at.hour]
        if comparable:
            forecast_errors.append(abs(sample.spread_bps - forecast_24h(cutoff, comparable[:14])))
        station_history.append((at, sample.spread_bps))
    return {
        "model": MODEL_NAME, "features": FEATURES, "threshold": round(threshold, 6),
        "train_size": 1_440, "calibration_size": 504, "test_size": len(cases),
        "positive_cases": sum(labels), "precision": round(float(precision), 4),
        "recall": round(float(recall), 4), "f1": round(float(f1), 4),
        "tp": int(tp), "tn": int(tn), "fp": int(fp), "fn": int(fn),
        "forecast_mae_bps": round(fmean(forecast_errors), 2),
        "forecast_cases": len(forecast_errors),
        "by_scenario": {
            kind: {
                "total": sum(label == kind for _, _, _, _, label in cases),
                "detected": sum(int(predicted) for (_, _, _, _, label), predicted in zip(cases, predictions)
                                if label == kind),
            }
            for kind in ("spread", "liquidity", "lag", "supplier", "drift")
        },
    }
