"""Closed deterministic run artifacts and opaque sealed-result ingestion."""

from __future__ import annotations

import hashlib
import json
import math
import os
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from ._errors import EvaluationContractError

_ARTIFACT_FORBIDDEN_KEYS = frozenset(
    {
        "gold_facts",
        "gold_labels",
        "held_out_entities",
        "reviewer_notes",
        "sealed_cases",
        "sealed_rows",
    }
)
_SEALED_FIELDS = frozenset(
    {"schema_version", "run_id", "dataset_version", "metrics", "failure_categories"}
)
_SEALED_METRIC_FIELDS = frozenset({"name", "value", "tier", "quadrant", "passed"})
_VALID_TIERS = frozenset({"T0", "T1", "T2", "T3"})
# EVAL-010/ADR-0048: the calibrated strategy rubric is quadrant ④ (BOUNDED JUDGEMENT — no
# ground truth for the individual case), non-gating, and reportable only alongside its own
# calibration agreement number. Named explicitly, rather than accepting any quadrant-④ metric,
# so an arbitrary metric cannot be relabelled from a golden T3/① claim into a weaker one by
# simply changing its tags (see test_opaque_sealed_metrics_cannot_be_relabelled_as_a_weaker_check).
_NAMED_QUADRANT_4_METRICS = frozenset(
    {"strategy_rubric_score", "strategy_rubric_calibration_agreement"}
)


def package_run_artifact(
    run: Mapping[str, object],
    evaluation: Mapping[str, object],
    output_path: str | os.PathLike[str],
) -> Path:
    """Write one deterministic, closed ZIP containing a run and public evaluation."""

    if not isinstance(run, Mapping) or not isinstance(evaluation, Mapping):
        raise EvaluationContractError("run and evaluation must be objects")
    if _contains_forbidden_key(run) or _contains_forbidden_key(evaluation):
        raise EvaluationContractError("run artifact contains prohibited sealed material")
    run_id = run.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise EvaluationContractError("run artifact needs a run_id")
    if evaluation.get("run_id") != run_id:
        raise EvaluationContractError("run and evaluation identifiers must match")

    run_bytes = _canonical_json(run)
    evaluation_bytes = _canonical_json(evaluation)
    files = {
        "evaluation.json": hashlib.sha256(evaluation_bytes).hexdigest(),
        "run.json": hashlib.sha256(run_bytes).hexdigest(),
    }
    manifest_bytes = _canonical_json(
        {
            "schema_version": "m1-run-artifact-v1",
            "run_id": run_id,
            "files": files,
        }
    )

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payloads = (
        ("manifest.json", manifest_bytes),
        ("run.json", run_bytes),
        ("evaluation.json", evaluation_bytes),
    )
    try:
        with zipfile.ZipFile(destination, mode="w") as archive:
            for name, content in payloads:
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    except OSError as exc:
        raise EvaluationContractError("run artifact could not be written") from exc
    return destination


def ingest_sealed_result(stdout: bytes) -> dict[str, object]:
    """Validate aggregate-only stdout from the separate sealed scorer.

    The accepted shape has no extensibility slot.  New fields therefore fail closed instead
    of accidentally becoming a channel for case-level or gold material.
    """

    if not isinstance(stdout, bytes):
        raise EvaluationContractError("sealed scorer stdout must be bytes")
    try:
        decoded: object = json.loads(stdout.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise EvaluationContractError("sealed scorer stdout is not one JSON object") from None
    if not isinstance(decoded, Mapping):
        raise EvaluationContractError("sealed scorer stdout must contain an object")
    if not all(isinstance(key, str) for key in decoded) or set(decoded) != _SEALED_FIELDS:
        raise EvaluationContractError("sealed aggregate has unexpected fields")

    schema_version = _nonempty_string(decoded.get("schema_version"), "schema_version")
    run_id = _nonempty_string(decoded.get("run_id"), "run_id")
    dataset_version = _nonempty_string(decoded.get("dataset_version"), "dataset_version")
    raw_metrics = _array(decoded.get("metrics"), "metrics")
    metrics: list[dict[str, object]] = []
    names: set[str] = set()
    for raw_metric in raw_metrics:
        if not isinstance(raw_metric, Mapping):
            raise EvaluationContractError("sealed metric must be an object")
        if not all(isinstance(key, str) for key in raw_metric) or set(raw_metric) != _SEALED_METRIC_FIELDS:
            raise EvaluationContractError("sealed metric has unexpected fields")
        name = _nonempty_string(raw_metric.get("name"), "metric name")
        if name in names:
            raise EvaluationContractError("sealed metric names must be unique")
        names.add(name)
        value = raw_metric.get("value")
        if (
            not isinstance(value, int | float)
            or isinstance(value, bool)
            or not math.isfinite(float(value))
        ):
            raise EvaluationContractError("sealed metric value must be finite")
        quadrant = raw_metric.get("quadrant")
        tier: object
        if quadrant == "①":
            if raw_metric.get("tier") != "T3":
                raise EvaluationContractError(
                    "sealed metrics must remain tagged T3 and quadrant ①"
                )
            tier = "T3"
        elif quadrant == "④" and name in _NAMED_QUADRANT_4_METRICS:
            if raw_metric.get("tier") not in _VALID_TIERS:
                raise EvaluationContractError(
                    "sealed non-gating quadrant ④ metrics must carry a valid tier"
                )
            tier = raw_metric["tier"]
        else:
            raise EvaluationContractError(
                "sealed metrics must remain tagged T3 and quadrant ①, or be one of the "
                "named non-gating quadrant ④ calibrated-rubric metrics"
            )
        passed = raw_metric.get("passed")
        if not isinstance(passed, bool):
            raise EvaluationContractError("sealed metric passed flag must be boolean")
        metrics.append(
            {
                "name": name,
                "value": float(value),
                "tier": tier,
                "quadrant": quadrant,
                "passed": passed,
            }
        )

    raw_categories = decoded.get("failure_categories")
    if not isinstance(raw_categories, Mapping) or not all(
        isinstance(key, str) and bool(key) for key in raw_categories
    ):
        raise EvaluationContractError("failure_categories must be an object")
    categories: dict[str, int] = {}
    for key in sorted(key for key in raw_categories if isinstance(key, str)):
        count = raw_categories[key]
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise EvaluationContractError("failure category counts must be non-negative integers")
        categories[key] = count

    metrics.sort(key=lambda item: str(item["name"]))
    return {
        "schema_version": schema_version,
        "run_id": run_id,
        "dataset_version": dataset_version,
        "metrics": metrics,
        "failure_categories": categories,
    }


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise EvaluationContractError("run artifact values must be valid JSON") from exc


def _contains_forbidden_key(value: object) -> bool:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if isinstance(key, str) and key.casefold() in _ARTIFACT_FORBIDDEN_KEYS:
                return True
            if _contains_forbidden_key(nested):
                return True
        return False
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return any(_contains_forbidden_key(item) for item in value)
    return False


def _nonempty_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise EvaluationContractError(f"{label} must be a non-empty string")
    return value


def _array(value: object, label: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise EvaluationContractError(f"{label} must be an array")
    return value
