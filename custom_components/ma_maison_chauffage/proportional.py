"""Pure helpers for the optional per-room adaptive proportional control."""
import math


TPI_INTERNAL_COEFFICIENT = 0.60
TPI_OUTDOOR_COEFFICIENT = 0.01
MIN_SAMPLE_SECONDS = 240
MAX_SAMPLE_SECONDS = 1800


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def add_sample(samples, now, temperature, outdoor, target, opening, relay_on, window_days=14):
    """Keep one observation per five minutes for a bounded rolling model."""
    cutoff = now - window_days * 86400
    kept = [item for item in samples if isinstance(item, list) and len(item) >= 6
            and _number(item[0]) and cutoff <= item[0] <= now]
    if kept and now - kept[-1][0] < 300:
        return kept, False
    kept.append([float(now), float(temperature), float(outdoor) if _number(outdoor) else None,
                 float(target), _clamp(float(opening)), bool(relay_on)])
    return kept[-4032:], True


def _thermal_model(samples):
    """Fit dTin/dt = gain * valve - loss * (Tin - Tout)."""
    rows = []
    for previous, current in zip(samples, samples[1:]):
        try:
            t0, inside0, outside0, _target0, opening0, relay0 = previous[:6]
            t1, inside1 = current[:2]
            elapsed = float(t1) - float(t0)
            inside0, inside1 = float(inside0), float(inside1)
            outside0, opening0 = float(outside0), float(opening0)
        except (TypeError, ValueError):
            continue
        if not (MIN_SAMPLE_SECONDS <= elapsed <= MAX_SAMPLE_SECONDS):
            continue
        if not all(math.isfinite(value) for value in (inside0, inside1, outside0, opening0)):
            continue
        slope = (inside1 - inside0) / (elapsed / 60)
        if not -0.15 <= slope <= 0.15:
            continue
        effective = _clamp(opening0) if relay0 else 0.0
        gradient = max(0.0, inside0 - outside0)
        rows.append((effective, -gradient, slope))
    if len(rows) < 6:
        return None, len(rows), 0.0
    s11 = sum(first * first for first, _, _ in rows)
    s22 = sum(second * second for _, second, _ in rows)
    s12 = sum(first * second for first, second, _ in rows)
    sy1 = sum(first * result for first, _, result in rows)
    sy2 = sum(second * result for _, second, result in rows)
    determinant = s11 * s22 - s12 * s12
    if determinant <= 1e-8:
        return None, len(rows), 0.0
    gain = (sy1 * s22 - sy2 * s12) / determinant
    loss = (s11 * sy2 - s12 * sy1) / determinant
    if not (0.002 <= gain <= 0.20 and 0.0 <= loss <= 0.02):
        return None, len(rows), 0.0
    mean = sum(result for _, _, result in rows) / len(rows)
    residual = sum((result - (gain * first + loss * second)) ** 2 for first, second, result in rows)
    total = sum((result - mean) ** 2 for _, _, result in rows)
    quality = _clamp(1 - residual / total) if total > 1e-8 else 0.0
    confidence = min(0.80, max(0.0, (len(rows) - 5) / 24)) * quality
    return (gain, loss), len(rows), confidence


def demand(samples, current, target, outdoor=None, maximum=100):
    """Blend immediate TPI demand with a learned thermal-model demand."""
    if not (_number(current) and _number(target)):
        return {"percent": 0, "tpi_percent": 0, "model_percent": None,
                "samples": 0, "confidence": 0.0}
    error = float(target) - float(current)
    external_term = (float(target) - float(outdoor)) if _number(outdoor) else 0.0
    tpi = _clamp(TPI_INTERNAL_COEFFICIENT * error + TPI_OUTDOOR_COEFFICIENT * external_term)
    if error <= -0.3:
        tpi = 0.0
    model, count, confidence = _thermal_model(samples)
    model_demand = None
    blended = tpi
    if model is not None and _number(outdoor):
        gain, loss = model
        # Compensate steady heat loss and close the remaining error in about one hour.
        model_demand = _clamp((loss * max(0.0, float(target) - float(outdoor)) + error / 60) / gain)
        if error <= -0.3:
            model_demand = 0.0
        blended = tpi * (1 - confidence) + model_demand * confidence
    maximum_fraction = _clamp(float(maximum) / 100)
    percent = round(_clamp(blended, 0.0, maximum_fraction) * 100)
    return {"percent": percent, "tpi_percent": round(tpi * 100, 1),
            "model_percent": None if model_demand is None else round(model_demand * 100, 1),
            "samples": count, "confidence": round(confidence, 3)}
