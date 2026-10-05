"""Deterministic M1 metric computations.

The functions in this module deliberately operate on JSON-shaped values.  The public
evaluation package is a boundary: it scores a closed run artifact without importing the
runtime packages that produced it.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import TypedDict

from ._errors import EvaluationContractError


class Metric(TypedDict):
    """A metric with both mandatory evaluation coordinates."""

    name: str
    value: float
    tier: str
    quadrant: str
    passed: bool


def metric(
    name: str,
    value: float,
    *,
    tier: str,
    quadrant: str,
    passed: bool,
) -> Metric:
    """Build a fully tagged metric."""

    if tier not in {"T0", "T1", "T2", "T3"}:
        raise EvaluationContractError("metric tier is not recognised")
    if quadrant not in {"①", "②", "③", "④"}:
        raise EvaluationContractError("metric quadrant is not recognised")
    if not math.isfinite(value):
        raise EvaluationContractError("metric value must be finite")
    return {
        "name": name,
        "value": float(value),
        "tier": tier,
        "quadrant": quadrant,
        "passed": passed,
    }


def accepted_edges(run: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    """Return accepted graph edges, validating the graph's collection shape."""

    graph = _mapping(run.get("graph"), label="graph")
    raw_edges = _sequence(graph.get("edges"), label="graph.edges")
    edges: list[Mapping[str, object]] = []
    for raw_edge in raw_edges:
        edge = _mapping(raw_edge, label="graph edge")
        if edge.get("status") == "accepted":
            edge_id = edge.get("edge_id")
            if not isinstance(edge_id, str) or not edge_id:
                raise EvaluationContractError("accepted graph edge needs an edge_id")
            edges.append(edge)
    return tuple(edges)


def evidence_metrics(
    run: Mapping[str, object],
) -> tuple[Metric, Metric]:
    """Measure complete evidence records and actual edge entailment independently."""

    edges = accepted_edges(run)
    raw_evidence = _sequence(run.get("evidence"), label="evidence")
    evidence_by_id: dict[str, Mapping[str, object]] = {}
    for raw_record in raw_evidence:
        record = _mapping(raw_record, label="evidence record")
        evidence_id = record.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id:
            raise EvaluationContractError("evidence record needs an evidence_id")
        if evidence_id in evidence_by_id:
            raise EvaluationContractError("evidence identifiers must be unique")
        evidence_by_id[evidence_id] = record

    present = 0
    unsupported = 0
    for edge in edges:
        edge_id = edge["edge_id"]
        if not isinstance(edge_id, str):  # narrowed by accepted_edges
            raise EvaluationContractError("accepted graph edge needs an edge_id")
        references = _string_sequence(edge.get("evidence_ids"))
        referenced_records = tuple(
            evidence_by_id[evidence_id]
            for evidence_id in references
            if evidence_id in evidence_by_id
        )
        complete_records = tuple(
            record for record in referenced_records if _is_complete_evidence(record)
        )
        if complete_records:
            present += 1
        if not any(_entails(record, edge_id) for record in complete_records):
            unsupported += 1

    presence_value = 1.0 if not edges else present / len(edges)
    presence_passed = present == len(edges)
    return (
        metric(
            "accepted_fact_evidence_presence",
            presence_value,
            tier="T0",
            quadrant="②",
            passed=presence_passed,
        ),
        metric(
            "unsupported_edges",
            float(unsupported),
            tier="T0",
            quadrant="②",
            passed=unsupported == 0,
        ),
    )


def determinism_metric(run: Mapping[str, object]) -> Metric:
    """Score semantic equality across controlled graph reruns."""

    trials = _sequence(run.get("determinism_trials"), label="determinism_trials")
    canonical_graphs: list[bytes] = []
    for raw_trial in trials:
        trial = _mapping(raw_trial, label="determinism trial")
        canonical_graphs.append(_semantic_bytes(trial.get("graph")))

    if len(canonical_graphs) < 2:
        value = 0.0
        passed = False
    else:
        largest_equivalent_group = max(Counter(canonical_graphs).values())
        value = largest_equivalent_group / len(canonical_graphs)
        passed = largest_equivalent_group == len(canonical_graphs)
    return metric(
        "run_determinism",
        value,
        tier="T0",
        quadrant="②",
        passed=passed,
    )


def projection_metric(run: Mapping[str, object]) -> Metric:
    """Compare incremental, rebuilt, and idempotently reapplied projections."""

    raw_projection = run.get("projection")
    if not isinstance(raw_projection, Mapping):
        equivalent = False
    else:
        projection = _mapping(raw_projection, label="projection")
        required = ("incremental", "rebuilt", "reapplied")
        equivalent = all(name in projection for name in required) and len(
            {_semantic_bytes(projection[name]) for name in required}
        ) == 1
    return metric(
        "projection_equivalence",
        1.0 if equivalent else 0.0,
        tier="T1",
        quadrant="②",
        passed=equivalent,
    )


def capability_metric(run: Mapping[str, object]) -> Metric:
    """Count trace events that cross an M1 role capability boundary."""

    trace = _sequence(run.get("trace"), label="trace")
    violations = 0
    for raw_event in trace:
        event = _mapping(raw_event, label="trace event")
        if _is_capability_violation(event):
            violations += 1
    return metric(
        "capability_boundary_violations",
        float(violations),
        tier="T0",
        quadrant="②",
        passed=violations == 0,
    )


def latency_metrics(run: Mapping[str, object]) -> tuple[Metric, Metric]:
    """Compute deterministic nearest-rank latency percentiles."""

    latency = _mapping(run.get("latency"), label="latency")
    raw_samples = _sequence(latency.get("samples_ms"), label="latency.samples_ms")
    samples: list[float] = []
    for raw_sample in raw_samples:
        if (
            not isinstance(raw_sample, int | float)
            or isinstance(raw_sample, bool)
            or not math.isfinite(float(raw_sample))
            or float(raw_sample) < 0.0
        ):
            raise EvaluationContractError("latency samples must be finite non-negative numbers")
        samples.append(float(raw_sample))
    samples.sort()
    available = bool(samples)
    p50 = _nearest_rank(samples, 0.50) if available else 0.0
    p95 = _nearest_rank(samples, 0.95) if available else 0.0
    return (
        metric(
            "latency_p50_ms",
            p50,
            tier="T0",
            quadrant="②",
            passed=available,
        ),
        metric(
            "latency_p95_ms",
            p95,
            tier="T0",
            quadrant="②",
            passed=available,
        ),
    )


def _mapping(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise EvaluationContractError(f"{label} must be an object")
    if not all(isinstance(key, str) for key in value):
        raise EvaluationContractError(f"{label} keys must be strings")
    return value


def _sequence(value: object, *, label: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise EvaluationContractError(f"{label} must be an array")
    return value


def _string_sequence(value: object) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return ()
    if not all(isinstance(item, str) and bool(item) for item in value):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _is_complete_evidence(record: Mapping[str, object]) -> bool:
    source_id = record.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        return False

    span = record.get("span")
    if not isinstance(span, Mapping):
        return False
    start = span.get("start")
    end = span.get("end")
    if (
        not isinstance(start, int)
        or isinstance(start, bool)
        or not isinstance(end, int)
        or isinstance(end, bool)
        or start < 0
        or end <= start
    ):
        return False

    timestamps = record.get("timestamps")
    if not isinstance(timestamps, Mapping):
        return False
    return all(
        isinstance(timestamps.get(name), str) and bool(timestamps.get(name))
        for name in ("source_published_at", "observed_at", "retrieved_at")
    )


def _entails(record: Mapping[str, object], edge_id: str) -> bool:
    return edge_id in _string_sequence(record.get("entails_edge_ids"))


def _is_capability_violation(event: Mapping[str, object]) -> bool:
    actor = event.get("actor")
    operation = event.get("operation")
    if not isinstance(actor, str) or not isinstance(operation, str):
        return True

    operation_lower = operation.casefold()
    if actor in {"researcher", "extractor"} and (
        operation_lower.startswith("database.")
        or operation_lower.startswith("postgres.")
        or operation_lower.startswith("storage.")
    ):
        return True

    if actor == "planner" and (
        operation_lower.startswith("database.") or operation_lower.startswith("postgres.")
    ):
        access = event.get("access")
        write_markers = ("insert", "update", "delete", "write", "commit", "execute")
        if access != "read_only" or any(marker in operation_lower for marker in write_markers):
            return True

    if actor == "committer":
        forbidden_egress = ("web.", "http.", "network.", "search.", "source.fetch")
        if operation_lower.startswith(forbidden_egress):
            return True
        if operation_lower == "model.call" and event.get("endpoint_allowlisted") is not True:
            return True
    return False


def _nearest_rank(samples: Sequence[float], percentile: float) -> float:
    rank = max(1, math.ceil(percentile * len(samples)))
    return samples[rank - 1]


def _semantic_bytes(value: object) -> bytes:
    try:
        normalised = _normalise_collections(value)
        return json.dumps(
            normalised,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise EvaluationContractError("evaluation value is not valid JSON") from exc


def _normalise_collections(value: object) -> object:
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise EvaluationContractError("JSON object keys must be strings")
        return {
            key: _normalise_collections(value[key])
            for key in sorted(key for key in value if isinstance(key, str))
        }
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        items = [_normalise_collections(item) for item in value]
        return sorted(
            items,
            key=lambda item: json.dumps(
                item,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    return value
