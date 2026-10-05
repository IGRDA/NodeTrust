"""Public M1 evaluation runner."""

from __future__ import annotations

from collections.abc import Mapping

from ._errors import EvaluationContractError
from .metrics import (
    Metric,
    capability_metric,
    determinism_metric,
    evidence_metrics,
    latency_metrics,
    projection_metric,
)


def evaluate_m1(run: Mapping[str, object]) -> dict[str, object]:
    """Evaluate the deterministic public M1 checks for one closed run.

    Metrics remain separate and carry both their ladder tier and matrix quadrant.  Only T0
    checks gate promotion; a T1 result is still reported, but does not get blended into a
    composite or silently change the T0 decision.
    """

    if not isinstance(run, Mapping):
        raise EvaluationContractError("run must be an object")
    run_id = run.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise EvaluationContractError("run needs a run_id")

    presence, unsupported = evidence_metrics(run)
    p50, p95 = latency_metrics(run)
    metrics: list[Metric] = [
        presence,
        unsupported,
        determinism_metric(run),
        projection_metric(run),
        capability_metric(run),
        p50,
        p95,
    ]
    promotion_allowed = all(
        item["passed"] for item in metrics if item["tier"] == "T0"
    )
    return {
        "schema_version": "m1-public-evaluation-v1",
        "run_id": run_id,
        "metrics": metrics,
        "promotion_allowed": promotion_allowed,
    }
