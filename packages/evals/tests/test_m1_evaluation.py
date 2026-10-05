"""Public M1 evaluation behaviour for EVAL-001 and EVAL-008.

These tests deliberately exercise only the package's public ``__init__`` surface.  The
sealed corpus is never opened: sealed-score examples below model only the aggregate stdout
contract of ``nodetrust eval score <run-artifact>``.
"""

from __future__ import annotations

import copy
import hashlib
import importlib
import json
import tarfile
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import NoReturn, cast

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

PUBLIC_M1_SYMBOLS = (
    "EvaluationContractError",
    "evaluate_m1",
    "package_run_artifact",
    "ingest_sealed_result",
)


class _MissingEvaluationContractError(Exception):
    """Placeholder type used only until the public package exists."""


@pytest.fixture
def api() -> ModuleType:
    """Load the public surface without turning a missing package into collection failure."""

    try:
        module = importlib.import_module("nodetrust_evals")
    except ImportError as exc:
        module = ModuleType("nodetrust_evals_missing_public_surface")
        reason = f"EVAL-001 public M1 surface is not importable: {type(exc).__name__}: {exc}"

        def missing_public_operation(*_args: object, **_kwargs: object) -> NoReturn:
            pytest.fail(reason, pytrace=False)

        setattr(module, "EvaluationContractError", _MissingEvaluationContractError)
        for name in PUBLIC_M1_SYMBOLS:
            if name != "EvaluationContractError":
                setattr(module, name, missing_public_operation)
        return module

    missing = [name for name in PUBLIC_M1_SYMBOLS if not hasattr(module, name)]
    if missing:
        reason = f"missing EVAL-001 public M1 symbols: {', '.join(missing)}"

        def missing_public_operation(*_args: object, **_kwargs: object) -> NoReturn:
            pytest.fail(reason, pytrace=False)

        if "EvaluationContractError" in missing:
            setattr(module, "EvaluationContractError", _MissingEvaluationContractError)
        for name in missing:
            if name != "EvaluationContractError":
                setattr(module, name, missing_public_operation)
    return module


def _valid_edge(edge_id: str = "edge-acme-beta") -> dict[str, object]:
    return {
        "edge_id": edge_id,
        "relationship": "acquired",
        "subject_entity_id": f"entity:buyer:{edge_id}",
        "object_entity_id": f"entity:target:{edge_id}",
        "status": "accepted",
        "evidence_ids": [f"evidence:{edge_id}"],
    }


def _valid_evidence(edge_id: str = "edge-acme-beta") -> dict[str, object]:
    return {
        "evidence_id": f"evidence:{edge_id}",
        "source_id": f"source:{edge_id}",
        "span": {"start": 17, "end": 83},
        "entails_edge_ids": [edge_id],
        "timestamps": {
            "source_published_at": "2026-01-02T00:00:00Z",
            "observed_at": "2026-01-03T00:00:00Z",
            "retrieved_at": "2026-01-03T00:00:01Z",
        },
    }


def _projection(edges: Sequence[Mapping[str, object]]) -> dict[str, object]:
    return {
        "nodes": ["entity:acme", "entity:beta"],
        "edges": [dict(edge) for edge in edges],
    }


def _valid_run() -> dict[str, object]:
    edge = _valid_edge()
    projected_edge = {
        "edge_id": edge["edge_id"],
        "relationship": edge["relationship"],
        "from": edge["subject_entity_id"],
        "to": edge["object_entity_id"],
    }
    graph_snapshot = {"edges": [copy.deepcopy(edge)]}
    projection = _projection([projected_edge])
    return {
        "schema_version": "m1",
        "run_id": "run-m1-001",
        "completed_at": "2026-01-03T00:01:00Z",
        "graph": graph_snapshot,
        "evidence": [_valid_evidence()],
        "determinism_trials": [
            {"trial_id": "original", "graph": copy.deepcopy(graph_snapshot)},
            {"trial_id": "reordered", "graph": copy.deepcopy(graph_snapshot)},
            {"trial_id": "repeat", "graph": copy.deepcopy(graph_snapshot)},
        ],
        "projection": {
            "incremental": copy.deepcopy(projection),
            "rebuilt": copy.deepcopy(projection),
            "reapplied": copy.deepcopy(projection),
        },
        "trace": [
            {
                "actor": "planner",
                "operation": "database.select",
                "access": "read_only",
                "at": "2026-01-03T00:00:00Z",
            },
            {
                "actor": "researcher",
                "operation": "source.fetch",
                "at": "2026-01-03T00:00:01Z",
            },
            {
                "actor": "extractor",
                "operation": "document.extract",
                "at": "2026-01-03T00:00:02Z",
            },
            {
                "actor": "committer",
                "operation": "model.call",
                "endpoint_allowlisted": True,
                "at": "2026-01-03T00:00:03Z",
            },
        ],
        "latency": {"samples_ms": [5.0, 10.0, 20.0, 40.0, 80.0]},
    }


def _as_mapping(value: object, *, label: str = "value") -> Mapping[str, object]:
    assert isinstance(value, Mapping), f"{label} must be a JSON-ready mapping"
    return cast(Mapping[str, object], value)


def _as_list(value: object, *, label: str = "value") -> list[object]:
    assert isinstance(value, list), f"{label} must be a JSON-ready list"
    return cast(list[object], value)


def _metric_index(report: object) -> dict[str, Mapping[str, object]]:
    report_mapping = _as_mapping(report, label="evaluation report")
    metrics = _as_list(report_mapping.get("metrics"), label="evaluation metrics")
    indexed: dict[str, Mapping[str, object]] = {}
    for raw_metric in metrics:
        metric = _as_mapping(raw_metric, label="metric")
        name = metric.get("name")
        assert isinstance(name, str) and name, "every metric needs a stable name"
        assert name not in indexed, f"duplicate metric name: {name}"
        indexed[name] = metric
    return indexed


def _promotion_allowed(report: object) -> bool:
    value = _as_mapping(report, label="evaluation report").get("promotion_allowed")
    assert isinstance(value, bool), "promotion_allowed must be an explicit boolean"
    return value


def _metric_number(metric: Mapping[str, object]) -> float:
    value = metric.get("value")
    assert isinstance(value, int | float) and not isinstance(value, bool)
    return float(value)


def _archive_members(path: Path) -> dict[str, bytes]:
    """Read a deterministic ZIP or TAR artifact without prescribing its container."""

    assert path.is_file(), "package_run_artifact must return a single archive file"
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if not name.endswith("/")]
            return {name.removeprefix("./"): archive.read(name) for name in names}
    if tarfile.is_tarfile(path):
        members: dict[str, bytes] = {}
        with tarfile.open(path) as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                stream = archive.extractfile(member)
                assert stream is not None
                members[member.name.removeprefix("./")] = stream.read()
        return members
    pytest.fail("run artifact must be a ZIP or TAR archive", pytrace=False)


def test_every_public_metric_has_a_tier_and_quadrant_without_a_composite(
    api: ModuleType,
) -> None:
    report = api.evaluate_m1(_valid_run())
    report_mapping = _as_mapping(report, label="evaluation report")
    metrics = _metric_index(report)

    expected_tags = {
        "accepted_fact_evidence_presence": ("T0", "②"),
        "unsupported_edges": ("T0", "②"),
        "run_determinism": ("T0", "②"),
        "projection_equivalence": ("T1", "②"),
        "capability_boundary_violations": ("T0", "②"),
        "latency_p50_ms": ("T0", "②"),
        "latency_p95_ms": ("T0", "②"),
    }
    assert expected_tags.keys() <= metrics.keys()
    for name, tags in expected_tags.items():
        assert (metrics[name].get("tier"), metrics[name].get("quadrant")) == tags
        assert isinstance(metrics[name].get("passed"), bool)

    assert not ({"score", "overall_score", "composite_score"} & report_mapping.keys())


def test_accepted_fact_without_a_complete_evidence_record_blocks_promotion(
    api: ModuleType,
) -> None:
    run = _valid_run()
    run["evidence"] = []

    report = api.evaluate_m1(run)
    metrics = _metric_index(report)

    assert _metric_number(metrics["accepted_fact_evidence_presence"]) == 0.0
    assert metrics["accepted_fact_evidence_presence"].get("passed") is False
    assert _metric_number(metrics["unsupported_edges"]) == 1.0
    assert _promotion_allowed(report) is False


@pytest.mark.parametrize(
    "missing_field",
    ["source_id", "span", "timestamps"],
)
def test_source_span_and_three_timestamps_are_part_of_evidence_presence(
    api: ModuleType,
    missing_field: str,
) -> None:
    run = _valid_run()
    evidence = copy.deepcopy(_valid_evidence())
    del evidence[missing_field]
    run["evidence"] = [evidence]

    report = api.evaluate_m1(run)

    assert _metric_number(_metric_index(report)["accepted_fact_evidence_presence"]) == 0.0
    assert _promotion_allowed(report) is False


@pytest.mark.parametrize(
    "missing_timestamp",
    ["source_published_at", "observed_at", "retrieved_at"],
)
def test_each_required_evidence_timestamp_must_be_present(
    api: ModuleType,
    missing_timestamp: str,
) -> None:
    run = _valid_run()
    evidence = copy.deepcopy(_valid_evidence())
    timestamps = dict(_as_mapping(evidence["timestamps"], label="evidence timestamps"))
    del timestamps[missing_timestamp]
    evidence["timestamps"] = timestamps
    run["evidence"] = [evidence]

    report = api.evaluate_m1(run)

    assert _metric_number(_metric_index(report)["accepted_fact_evidence_presence"]) == 0.0
    assert _promotion_allowed(report) is False


def test_an_existing_but_non_entailing_span_is_an_unsupported_edge(
    api: ModuleType,
) -> None:
    run = _valid_run()
    evidence = copy.deepcopy(_valid_evidence())
    evidence["entails_edge_ids"] = []
    run["evidence"] = [evidence]

    report = api.evaluate_m1(run)
    metrics = _metric_index(report)

    assert _metric_number(metrics["accepted_fact_evidence_presence"]) == 1.0
    assert _metric_number(metrics["unsupported_edges"]) == 1.0
    assert metrics["unsupported_edges"].get("passed") is False
    assert _promotion_allowed(report) is False


def test_rejected_edges_do_not_masquerade_as_unsupported_accepted_facts(
    api: ModuleType,
) -> None:
    run = _valid_run()
    rejected = _valid_edge("edge-rejected")
    rejected["status"] = "rejected"
    rejected["evidence_ids"] = []
    graph = _as_mapping(run["graph"], label="graph")
    accepted_edges = _as_list(graph["edges"], label="graph edges")
    run["graph"] = {"edges": [*accepted_edges, rejected]}

    metrics = _metric_index(api.evaluate_m1(run))

    assert _metric_number(metrics["accepted_fact_evidence_presence"]) == 1.0
    assert _metric_number(metrics["unsupported_edges"]) == 0.0


def test_reordered_trials_are_stable_but_a_changed_graph_disqualifies_the_run(
    api: ModuleType,
) -> None:
    stable = _valid_run()
    stable_report = api.evaluate_m1(stable)
    stable_metric = _metric_index(stable_report)["run_determinism"]
    assert _metric_number(stable_metric) == 1.0
    assert stable_metric.get("passed") is True

    changed = _valid_run()
    changed["determinism_trials"] = [
        {
            "trial_id": "original",
            "graph": {"edges": [copy.deepcopy(_valid_edge())]},
        },
        {"trial_id": "changed", "graph": {"edges": []}},
        {
            "trial_id": "repeat",
            "graph": {"edges": [copy.deepcopy(_valid_edge())]},
        },
    ]
    changed_report = api.evaluate_m1(changed)
    changed_metric = _metric_index(changed_report)["run_determinism"]
    assert _metric_number(changed_metric) < 1.0
    assert changed_metric.get("passed") is False
    assert _promotion_allowed(changed_report) is False


@settings(
    max_examples=24,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    edge_order=st.permutations((0, 1, 2)),
    evidence_order=st.permutations((0, 1, 2)),
)
def test_evaluation_is_a_function_of_semantics_not_input_order(
    api: ModuleType,
    edge_order: Sequence[int],
    evidence_order: Sequence[int],
) -> None:
    edge_ids = ("edge-a", "edge-b", "edge-c")
    edges = [_valid_edge(edge_id) for edge_id in edge_ids]
    evidence = [_valid_evidence(edge_id) for edge_id in edge_ids]

    baseline = _valid_run()
    baseline["graph"] = {"edges": copy.deepcopy(edges)}
    baseline["evidence"] = copy.deepcopy(evidence)
    baseline["determinism_trials"] = [
        {"trial_id": "one", "graph": {"edges": copy.deepcopy(edges)}},
        {"trial_id": "two", "graph": {"edges": list(reversed(copy.deepcopy(edges)))}},
        {"trial_id": "three", "graph": {"edges": copy.deepcopy(edges)}},
    ]

    permuted = copy.deepcopy(baseline)
    permuted["graph"] = {"edges": [copy.deepcopy(edges[index]) for index in edge_order]}
    permuted["evidence"] = [copy.deepcopy(evidence[index]) for index in evidence_order]

    assert _as_mapping(api.evaluate_m1(permuted)) == _as_mapping(api.evaluate_m1(baseline))


def test_incremental_rebuilt_and_reapplied_projections_must_be_equivalent(
    api: ModuleType,
) -> None:
    valid_report = api.evaluate_m1(_valid_run())
    valid_metric = _metric_index(valid_report)["projection_equivalence"]
    assert _metric_number(valid_metric) == 1.0
    assert valid_metric.get("passed") is True
    assert valid_metric.get("tier") == "T1"
    assert valid_metric.get("quadrant") == "②"

    divergent = _valid_run()
    projection = copy.deepcopy(dict(_as_mapping(divergent["projection"], label="projection")))
    projection["rebuilt"] = {"nodes": ["entity:acme", "entity:beta"], "edges": []}
    divergent["projection"] = projection

    divergent_metric = _metric_index(api.evaluate_m1(divergent))["projection_equivalence"]
    assert _metric_number(divergent_metric) == 0.0
    assert divergent_metric.get("passed") is False


def test_forbidden_process_capabilities_are_counted_deterministically(
    api: ModuleType,
) -> None:
    run = _valid_run()
    trace = _as_list(run["trace"], label="trace")
    run["trace"] = [
        *trace,
        {
            "actor": "researcher",
            "operation": "database.select",
            "access": "read_only",
            "at": "2026-01-03T00:00:04Z",
        },
        {
            "actor": "committer",
            "operation": "web.fetch",
            "at": "2026-01-03T00:00:05Z",
        },
    ]

    report = api.evaluate_m1(run)
    metric = _metric_index(report)["capability_boundary_violations"]

    assert _metric_number(metric) == 2.0
    assert metric.get("passed") is False
    assert metric.get("tier") == "T0"
    assert metric.get("quadrant") == "②"
    assert _promotion_allowed(report) is False


def test_latency_is_reported_as_deterministic_arithmetic_not_a_judgement(
    api: ModuleType,
) -> None:
    metrics = _metric_index(api.evaluate_m1(_valid_run()))

    assert _metric_number(metrics["latency_p50_ms"]) == 20.0
    assert _metric_number(metrics["latency_p95_ms"]) == 80.0
    for name in ("latency_p50_ms", "latency_p95_ms"):
        assert metrics[name].get("tier") == "T0"
        assert metrics[name].get("quadrant") == "②"


def test_run_artifact_is_closed_manifested_and_byte_deterministic(
    api: ModuleType,
    tmp_path: Path,
) -> None:
    run = _valid_run()
    report = api.evaluate_m1(run)

    first = Path(api.package_run_artifact(run, report, tmp_path / "first.artifact"))
    second = Path(api.package_run_artifact(run, report, tmp_path / "second.artifact"))

    assert (
        hashlib.sha256(first.read_bytes()).digest() == hashlib.sha256(second.read_bytes()).digest()
    )
    members = _archive_members(first)
    assert set(members) == {"manifest.json", "run.json", "evaluation.json"}

    manifest_raw = json.loads(members["manifest.json"])
    manifest = _as_mapping(manifest_raw, label="artifact manifest")
    assert set(manifest) == {"schema_version", "run_id", "files"}
    assert isinstance(manifest["schema_version"], str) and manifest["schema_version"]
    assert manifest["run_id"] == run["run_id"]
    file_digests = _as_mapping(manifest["files"], label="manifest files")
    assert file_digests == {
        "evaluation.json": hashlib.sha256(members["evaluation.json"]).hexdigest(),
        "run.json": hashlib.sha256(members["run.json"]).hexdigest(),
    }
    assert json.loads(members["run.json"]) == run
    assert json.loads(members["evaluation.json"]) == report


def test_run_artifact_refuses_sealed_rows_or_gold_labels(
    api: ModuleType,
    tmp_path: Path,
) -> None:
    report = api.evaluate_m1(_valid_run())
    for forbidden_field in ("sealed_rows", "gold_labels", "held_out_entities"):
        run = _valid_run()
        run[forbidden_field] = [{"entity_id": "must-never-cross-the-boundary"}]
        with pytest.raises(api.EvaluationContractError):
            api.package_run_artifact(run, report, tmp_path / f"{forbidden_field}.artifact")


def _sealed_aggregate() -> dict[str, object]:
    return {
        "schema_version": "1",
        "run_id": "run-m1-001",
        "dataset_version": "sealed-m1-v1",
        "metrics": [
            {
                "name": "gold_fact_precision",
                "value": 0.91,
                "tier": "T3",
                "quadrant": "①",
                "passed": True,
            },
            {
                "name": "gold_fact_recall",
                "value": 0.87,
                "tier": "T3",
                "quadrant": "①",
                "passed": True,
            },
        ],
        "failure_categories": {"missing_edge": 2, "wrong_direction": 1},
    }


def test_opaque_sealed_result_ingests_only_aggregates_and_keeps_t3_separate(
    api: ModuleType,
) -> None:
    payload = _sealed_aggregate()
    stdout = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()

    summary = api.ingest_sealed_result(stdout)
    summary_mapping = _as_mapping(summary, label="sealed aggregate summary")
    metrics = _metric_index(summary)

    assert summary_mapping.get("run_id") == "run-m1-001"
    assert summary_mapping.get("dataset_version") == "sealed-m1-v1"
    assert summary_mapping.get("failure_categories") == {
        "missing_edge": 2,
        "wrong_direction": 1,
    }
    assert {(metric.get("tier"), metric.get("quadrant")) for metric in metrics.values()} == {
        ("T3", "①")
    }
    assert not ({"facts", "cases", "gold_labels", "entity_ids"} & summary_mapping.keys())
    assert not ({"score", "overall_score", "composite_score"} & summary_mapping.keys())


@pytest.mark.parametrize(
    "forbidden_field",
    ["facts", "cases", "gold_labels", "held_out_entities", "reviewer_notes"],
)
def test_opaque_sealed_result_rejects_fact_level_or_gold_material(
    api: ModuleType,
    forbidden_field: str,
) -> None:
    payload = _sealed_aggregate()
    payload[forbidden_field] = [{"secret": "held-out-case-material"}]

    with pytest.raises(api.EvaluationContractError) as raised:
        api.ingest_sealed_result(json.dumps(payload).encode())

    assert "held-out-case-material" not in str(raised.value)


@pytest.mark.parametrize("missing_tag", ["tier", "quadrant"])
def test_opaque_sealed_metrics_without_both_tags_are_unusable(
    api: ModuleType,
    missing_tag: str,
) -> None:
    payload = _sealed_aggregate()
    metrics = _as_list(payload["metrics"], label="sealed metrics")
    first = dict(_as_mapping(metrics[0], label="sealed metric"))
    del first[missing_tag]
    payload["metrics"] = [first, metrics[1]]

    with pytest.raises(api.EvaluationContractError):
        api.ingest_sealed_result(json.dumps(payload).encode())


def test_opaque_sealed_metrics_cannot_be_relabelled_as_a_weaker_check(
    api: ModuleType,
) -> None:
    payload = _sealed_aggregate()
    metrics = _as_list(payload["metrics"], label="sealed metrics")
    first = dict(_as_mapping(metrics[0], label="sealed metric"))
    first["tier"] = "T0"
    first["quadrant"] = "④"
    payload["metrics"] = [first, metrics[1]]

    with pytest.raises(api.EvaluationContractError):
        api.ingest_sealed_result(json.dumps(payload).encode())


def test_opaque_sealed_result_accepts_the_named_calibrated_strategy_rubric_metrics(
    api: ModuleType,
) -> None:
    """EVAL-010/ADR-0048: a calibrated, non-gating quadrant ④ rubric score is reportable
    only alongside its own calibration-agreement number — both named explicitly, never any
    arbitrary metric claiming quadrant ④.
    """

    payload = _sealed_aggregate()
    metrics = _as_list(payload["metrics"], label="sealed metrics")
    metrics.append(
        {
            "name": "strategy_rubric_score",
            "value": 3.8,
            "tier": "T0",
            "quadrant": "④",
            "passed": True,
        }
    )
    metrics.append(
        {
            "name": "strategy_rubric_calibration_agreement",
            "value": 0.83,
            "tier": "T0",
            "quadrant": "④",
            "passed": True,
        }
    )

    summary = api.ingest_sealed_result(json.dumps(payload).encode())
    metric_index = _metric_index(summary)

    assert metric_index["strategy_rubric_score"]["quadrant"] == "④"
    assert metric_index["strategy_rubric_score"]["tier"] == "T0"
    assert metric_index["strategy_rubric_calibration_agreement"]["value"] == 0.83


def test_opaque_sealed_result_rejects_an_arbitrary_metric_claiming_quadrant_4(
    api: ModuleType,
) -> None:
    """Only the two named rubric metrics may use quadrant ④ — an arbitrary metric name still
    cannot buy a weaker (model-judged, no ground truth) claim just by asking for one.
    """

    payload = _sealed_aggregate()
    metrics = _as_list(payload["metrics"], label="sealed metrics")
    metrics.append(
        {
            "name": "some_other_metric",
            "value": 0.5,
            "tier": "T0",
            "quadrant": "④",
            "passed": True,
        }
    )

    with pytest.raises(api.EvaluationContractError):
        api.ingest_sealed_result(json.dumps(payload).encode())


def test_opaque_sealed_result_rejects_the_rubric_metric_with_an_invalid_tier(
    api: ModuleType,
) -> None:
    payload = _sealed_aggregate()
    metrics = _as_list(payload["metrics"], label="sealed metrics")
    metrics.append(
        {
            "name": "strategy_rubric_score",
            "value": 3.8,
            "tier": "not-a-real-tier",
            "quadrant": "④",
            "passed": True,
        }
    )

    with pytest.raises(api.EvaluationContractError):
        api.ingest_sealed_result(json.dumps(payload).encode())
