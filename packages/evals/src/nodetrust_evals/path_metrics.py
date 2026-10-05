"""Public T0 invariants for evidence-backed paths and exposure intervals."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeGuard, cast

from ._errors import EvaluationContractError

Path = Mapping[str, object]


def evaluate_path_metrics(
    *,
    paths: Sequence[Path],
    prior_exposures: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Evaluate closed path invariants without treating indeterminacy as an error.

    Invalid interval ordering, unsupported hops, missing derivation evidence, cycles and
    lower-bound regressions are rejected individually.  The report retains valid uncertain
    intervals so an honest unknown cannot be mistaken for a validation failure.
    """

    prior_by_id = _prior_by_id(prior_exposures)
    rejected: list[str] = []
    exposures: list[dict[str, object]] = []
    invalid_intervals = unsupported_paths = missing_derivations = cyclic_paths = regressions = 0
    latency_samples: list[int | float] = []
    latency_context: tuple[str, str] | None = None

    for path in paths:
        path_id = _path_id(path)
        exposure = _exposure(path)
        lower, upper = exposure
        invalid_interval = lower > upper
        supported = _is_supported(path)
        derivation_complete = _has_derivation(path)
        cyclic = _is_cyclic(path)
        prior_lower = prior_by_id.get(path_id)
        regressed = prior_lower is not None and lower < prior_lower
        invalid_intervals += int(invalid_interval)
        unsupported_paths += int(not supported)
        missing_derivations += int(not derivation_complete)
        cyclic_paths += int(cyclic)
        regressions += int(regressed)
        if invalid_interval or not supported or not derivation_complete or cyclic or regressed:
            rejected.append(path_id)
            continue

        exposures.append(
            {
                "path_id": path_id,
                "lower": lower,
                "upper": upper,
                "status": "indeterminate" if lower < upper else "determinate",
            }
        )
        latency = path.get("latency_ms")
        if isinstance(latency, int | float) and not isinstance(latency, bool) and latency >= 0:
            latency_samples.append(latency)
            context = _latency_context(path)
            if latency_context is None:
                latency_context = context
            elif latency_context != context:
                raise EvaluationContractError("path latency samples require one dataset and config")

    total = len(paths)
    metrics = [
        _metric("exposure_interval_violation_rate", _ratio(invalid_intervals, total), invalid_intervals == 0),
        _metric("derivation_completeness", _ratio(total - missing_derivations, total), missing_derivations == 0),
        _metric("unsupported_hop_rate", _ratio(unsupported_paths, total), unsupported_paths == 0),
        _metric("exposure_lower_bound_monotonicity", _ratio(total - regressions, total), regressions == 0),
        _metric("cyclic_path_rate", _ratio(cyclic_paths, total), cyclic_paths == 0),
    ]
    if latency_samples and latency_context is not None:
        metrics.append(_latency_metric(latency_samples, *latency_context))
    return {
        "rejected_path_ids": rejected,
        "exposures": exposures,
        "metrics": metrics,
    }


def _path_id(path: Path) -> str:
    path_id = path.get("path_id")
    if not isinstance(path_id, str) or not path_id:
        raise EvaluationContractError("path_id must be a nonblank string")
    return path_id


def _exposure(path: Path) -> tuple[float, float]:
    raw = path.get("exposure")
    if not isinstance(raw, Mapping):
        raise EvaluationContractError("path exposure must be an object")
    lower, upper = raw.get("lower"), raw.get("upper")
    if not _is_share(lower) or not _is_share(upper):
        raise EvaluationContractError("path exposure bounds must be finite shares")
    return float(lower), float(upper)


def _is_share(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and 0.0 <= value <= 1.0


def _is_supported(path: Path) -> bool:
    return all(bool(hop.get("supported")) for hop in _hops(path))


def _has_derivation(path: Path) -> bool:
    hops = _hops(path)
    return bool(hops) and all(bool(_string_sequence(hop.get("evidence_ids"))) for hop in hops)


def _is_cyclic(path: Path) -> bool:
    raw_nodes = path.get("nodes")
    nodes = _string_sequence(raw_nodes)
    return bool(nodes) and len(nodes) != len(set(nodes))


def _hops(path: Path) -> tuple[Mapping[str, object], ...]:
    raw_hops = path.get("hops")
    if isinstance(raw_hops, str | bytes) or not isinstance(raw_hops, Sequence):
        return ()
    return tuple(cast(Mapping[str, object], hop) for hop in raw_hops if isinstance(hop, Mapping))


def _string_sequence(value: object) -> tuple[str, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _prior_by_id(values: Sequence[Mapping[str, object]]) -> dict[str, float]:
    result: dict[str, float] = {}
    for value in values:
        path_id, lower = value.get("path_id"), value.get("lower")
        if not isinstance(path_id, str) or not _is_share(lower) or path_id in result:
            raise EvaluationContractError("prior exposure must have a unique path_id and share")
        result[path_id] = float(lower)
    return result


def _latency_context(path: Path) -> tuple[str, str]:
    dataset_version, config_hash = path.get("dataset_version"), path.get("config_hash")
    if not isinstance(dataset_version, str) or not dataset_version:
        raise EvaluationContractError("path latency requires dataset_version")
    if not isinstance(config_hash, str) or len(config_hash) != 64:
        raise EvaluationContractError("path latency requires a 64-character config_hash")
    return dataset_version, config_hash


def _metric(name: str, value: float, passed: bool) -> dict[str, object]:
    return {
        "name": name,
        "value": value,
        "tier": "T0",
        "quadrant": "②",
        "passed": passed,
    }


def _latency_metric(
    samples: Sequence[int | float], dataset_version: str, config_hash: str
) -> dict[str, object]:
    return {
        "name": "path_latency_ms",
        "value": max(samples),
        "tier": "T0",
        "quadrant": "②",
        "dataset_version": dataset_version,
        "config_hash": config_hash,
    }


def _ratio(numerator: int, denominator: int) -> float:
    return 1.0 if denominator == 0 else numerator / denominator
