"""Evaluation metrics (docs/contracts.md section 1 "Metrics"; section 7 base-rate predictor).

One implementation, shared by model training/evaluation (ml/) and the quality gate, so both report the
same numbers. Pure Python: it adds no dependency to ipl_core.

Definitions:
- Every metric is computed over **non-terminal states** only; the caller passes exactly those.
- `log_loss`: mean of -[y log p + (1-y) log(1-p)], with p clipped to [1e-15, 1 - 1e-15].
- `brier`: mean of (p - y)^2.
- `accuracy`: share of states where (p >= 0.5) equals y (threshold 0.5; p = 0.5 counts as a win).
- **Match-weighted (primary):** each metric is computed per match over that match's states, then the
  plain mean over matches is taken. **State-weighted (secondary):** pooled over all states.
- Calibration: 10 equal-width probability bins [0.0, 0.1), [0.1, 0.2), ..., [0.9, 1.0] (p = 1.0 falls in
  the last bin). Per bin: state count, mean predicted probability and observed win rate.
- Expected calibration error (ECE): sum over non-empty bins of (bin weight / total weight) *
  |observed - mean predicted|. State-weighted ECE gives each state weight 1 (the contract's
  calibration bins). Match-weighted ECE gives each state weight 1 / (states in its match), so every
  match counts equally, like the primary metrics.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Hashable, Sequence

EPS = 1e-15
THRESHOLD = 0.5
CALIBRATION_BINS = 10
METRICS = ("log_loss", "brier", "accuracy")


def _pointwise(y: int, p: float) -> tuple[float, float, float]:
    q = min(max(p, EPS), 1 - EPS)
    log_loss = -math.log(q) if y == 1 else -math.log(1 - q)
    return log_loss, (p - y) ** 2, float((p >= THRESHOLD) == (y == 1))


def _check(labels: Sequence[int], probs: Sequence[float], groups: Sequence[Hashable]) -> None:
    if not (len(labels) == len(probs) == len(groups)) or not labels:
        raise ValueError("labels, probabilities and match ids must be non-empty and of equal length")
    if any(y not in (0, 1) for y in labels):
        raise ValueError("labels must be 0 or 1")
    if any(not (0.0 <= p <= 1.0) or math.isnan(p) for p in probs):
        raise ValueError("probabilities must lie in [0, 1]")


def per_match(labels: Sequence[int], probs: Sequence[float], groups: Sequence[Hashable]) -> dict:
    """match id -> {"log_loss", "brier", "accuracy", "n_states"}, each the mean over that match's states."""
    _check(labels, probs, groups)
    sums: dict = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for y, p, g in zip(labels, probs, groups):
        s = sums[g]
        for i, value in enumerate(_pointwise(int(y), float(p))):
            s[i] += value
        s[3] += 1
    return {g: {"log_loss": s[0] / s[3], "brier": s[1] / s[3], "accuracy": s[2] / s[3], "n_states": s[3]}
            for g, s in sums.items()}


def calibration(probs: Sequence[float], labels: Sequence[int], weights: Sequence[float] | None = None,
                bins: int = CALIBRATION_BINS) -> list[dict]:
    """Equal-width reliability bins; with weights, mean predicted and observed are weighted means."""
    weights = weights if weights is not None else [1.0] * len(probs)
    acc = [[0, 0.0, 0.0, 0.0] for _ in range(bins)]       # count, weight, weighted p, weighted y
    for p, y, w in zip(probs, labels, weights):
        b = min(int(p * bins), bins - 1)
        acc[b][0] += 1
        acc[b][1] += w
        acc[b][2] += w * p
        acc[b][3] += w * y
    out = []
    for b, (count, weight, wp, wy) in enumerate(acc):
        out.append({
            "bin": f"{b / bins:.1f}-{(b + 1) / bins:.1f}",
            "count": count,
            "weight": weight,
            "mean_predicted": wp / weight if weight else None,
            "observed": wy / weight if weight else None,
        })
    return out


def expected_calibration_error(bins_: list[dict]) -> float:
    total = sum(b["weight"] for b in bins_)
    return sum(b["weight"] / total * abs(b["observed"] - b["mean_predicted"]) for b in bins_ if b["weight"])


def evaluate(labels: Sequence[int], probs: Sequence[float], groups: Sequence[Hashable],
             bins: int = CALIBRATION_BINS) -> dict:
    """The contract's metric set: both views, counts, calibration bins and ECE."""
    matches = per_match(labels, probs, groups)
    n = len(labels)
    pooled = [0.0, 0.0, 0.0]
    for y, p in zip(labels, probs):
        for i, value in enumerate(_pointwise(int(y), float(p))):
            pooled[i] += value
    state_bins = calibration(probs, labels, bins=bins)
    match_weights = [1.0 / matches[g]["n_states"] for g in groups]
    match_bins = calibration(probs, labels, match_weights, bins=bins)
    return {
        "match_weighted": {m: sum(v[m] for v in matches.values()) / len(matches) for m in METRICS},
        "state_weighted": dict(zip(METRICS, (s / n for s in pooled))),
        "n_matches": len(matches),
        "n_states": n,
        "ece": {"state_weighted": expected_calibration_error(state_bins),
                "match_weighted": expected_calibration_error(match_bins)},
        "calibration": [{k: b[k] for k in ("bin", "count", "mean_predicted", "observed")} for b in state_bins],
    }


def base_rate(match_labels: dict[Hashable, int]) -> float:
    """Section 7: chasing-team wins / eligible training matches, one count per match."""
    if not match_labels:
        raise ValueError("no training matches")
    return sum(match_labels.values()) / len(match_labels)
