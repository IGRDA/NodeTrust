"""Experiment-diff attribution contract for T157."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

import nodetrust_cli


def test_t157_single_changed_axis_can_be_attributed() -> None:
    report = _diff(
        _run(model_assignment={"extractor": "provider-a/model-1"}),
        _run(model_assignment={"extractor": "provider-b/model-2"}),
    )

    assert report["changed_axes"] == ["model_assignment"]
    assert report["attribution"] == {
        "axis": "model_assignment",
        "status": "attributed",
    }
    assert report["attribution_refused"] is False


def test_t157_multiple_changed_axes_report_deltas_but_refuse_attribution() -> None:
    report = _diff(
        _run(
            model_assignment={"extractor": "provider-a/model-1"},
            source_set=["registry-a"],
        ),
        _run(
            model_assignment={"extractor": "provider-b/model-2"},
            source_set=["registry-a", "registry-b"],
            metric_value=0.8,
        ),
    )

    assert report["changed_axes"] == ["model_assignment", "source_set"]
    assert report["metric_deltas"] == [
        {
            "tier": "T0",
            "metric_name": "graph_consistency",
            "before": 1.0,
            "after": 0.8,
            "delta": -0.2,
        }
    ]
    assert report["attribution"] is None
    assert report["attribution_refused"] is True
    assert report["refusal_reason"] == "multiple_axes_changed"


def test_t157_prompt_and_policy_changes_cannot_be_misattributed_to_one_axis() -> None:
    report = _diff(
        _run(prompt_versions={"extractor": "prompt-v1"}, policy_version="policy-v1"),
        _run(prompt_versions={"extractor": "prompt-v2"}, policy_version="policy-v2"),
    )

    assert report["changed_axes"] == ["prompt_versions", "policy_version"]
    assert report["attribution"] is None
    assert report["attribution_refused"] is True
    assert "prompt_versions" in cast(str, report["refusal_message"])
    assert "policy_version" in cast(str, report["refusal_message"])


def _diff(
    left: Mapping[str, object], right: Mapping[str, object]
) -> Mapping[str, object]:
    differ = getattr(nodetrust_cli, "diff_experiments", None)
    assert callable(differ), "T157 requires the public experiment-diff boundary"
    report = differ(left_run=left, right_run=right)
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _run(
    *,
    model_assignment: Mapping[str, str] | None = None,
    source_set: list[str] | None = None,
    prompt_versions: Mapping[str, str] | None = None,
    policy_version: str = "policy-v1",
    metric_value: float = 1.0,
) -> dict[str, object]:
    return {
        "config": {
            "orchestrator_adapter": "orchestrator-v1",
            "research_adapter": "research-v1",
            "model_assignment": dict(model_assignment or {"extractor": "provider-a/model-1"}),
            "source_set": list(source_set or ["registry-a"]),
            "dataset_version": "dataset-sha256-a",
            "prompt_versions": dict(prompt_versions or {"extractor": "prompt-v1"}),
            "policy_version": policy_version,
            "code_commit": "commit-a",
            "seed": 1,
        },
        "metrics": [
            {
                "tier": "T0",
                "metric_name": "graph_consistency",
                "value": metric_value,
                "dataset_version": "dataset-sha256-a",
            }
        ],
    }
