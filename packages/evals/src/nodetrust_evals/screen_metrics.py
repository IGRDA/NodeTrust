"""Public T0 operational metrics for retained SCREEN rows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ._errors import EvaluationContractError


def evaluate_screen_metrics(
    *, rows: Sequence[Mapping[str, object]], capacity: int
) -> dict[str, object]:
    """Report safety and throughput dimensions separately without truncating a list."""

    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
        raise EvaluationContractError("SCREEN capacity must be a positive integer")
    retained_ids = _retained_row_ids(rows)
    total = len(rows)
    false_merges = sum(row.get("false_merge") is True for row in rows)
    calibrated = sum(row.get("outcome") == row.get("expected_outcome") for row in rows)
    concern_rows = tuple(row for row in rows if row.get("concern") is True)
    unsupported = sum(row.get("supported") is not True for row in concern_rows)
    latency, dataset_version, config_hash = _latency(rows)
    return {
        "retained_row_ids": retained_ids,
        "metrics": [
            _metric("screen_row_retention_rate", _ratio(len(retained_ids), total)),
            _metric("screen_false_merge_rate", _ratio(false_merges, total)),
            _metric("screen_outcome_calibration", _ratio(calibrated, total)),
            _metric("unsupported_concern_rate", _ratio(unsupported, len(concern_rows))),
            _metric(
                "screen_latency_ms",
                latency,
                dataset_version=dataset_version,
                config_hash=config_hash,
            ),
            _metric("screen_capacity_utilization", total / capacity),
        ],
    }


def _retained_row_ids(rows: Sequence[Mapping[str, object]]) -> list[str]:
    retained: list[str] = []
    seen: set[str] = set()
    for row in rows:
        row_id = row.get("row_id")
        if not isinstance(row_id, str) or not row_id:
            raise EvaluationContractError("SCREEN row_id must be nonblank")
        if row_id not in seen:
            retained.append(row_id)
            seen.add(row_id)
    return retained


def _latency(rows: Sequence[Mapping[str, object]]) -> tuple[float, str, str]:
    if not rows:
        return 0.0, "empty-screen", "0" * 64
    samples: list[float] = []
    context: tuple[str, str] | None = None
    for row in rows:
        raw_latency = row.get("latency_ms")
        if not isinstance(raw_latency, int | float) or isinstance(raw_latency, bool) or raw_latency < 0:
            raise EvaluationContractError("SCREEN latency must be nonnegative")
        dataset_version, config_hash = row.get("dataset_version"), row.get("config_hash")
        if not isinstance(dataset_version, str) or not dataset_version:
            raise EvaluationContractError("SCREEN latency requires dataset_version")
        if not isinstance(config_hash, str) or len(config_hash) != 64:
            raise EvaluationContractError("SCREEN latency requires config_hash")
        row_context = (dataset_version, config_hash)
        if context is None:
            context = row_context
        elif context != row_context:
            raise EvaluationContractError("SCREEN latency inputs must share one dataset and config")
        samples.append(float(raw_latency))
    if context is None:  # narrowed by the nonempty case above
        raise RuntimeError("SCREEN latency context missing")
    return max(samples), *context


def _metric(
    metric_name: str,
    value: float,
    *,
    dataset_version: str | None = None,
    config_hash: str | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "metric_name": metric_name,
        "value": {"value": value},
        "tier": "T0",
        "quadrant": "②",
    }
    if dataset_version is not None and config_hash is not None:
        result["dataset_version"] = dataset_version
        result["config_hash"] = config_hash
    return result


def _ratio(numerator: int, denominator: int) -> float:
    return 1.0 if denominator == 0 else numerator / denominator
