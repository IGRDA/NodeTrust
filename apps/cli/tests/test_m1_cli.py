"""M1 operator CLI contract tests for OPS-002.

These tests exercise the public command grammar through a narrow, framework-neutral
entry point.  The services and scorer are structural test doubles: no database,
network, model, graph, or sealed-evaluator implementation is imported here.
"""

from __future__ import annotations

import importlib
import importlib.util
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

import pytest


class CliMain(Protocol):
    """Public CLI seam; the concrete parser/framework is deliberately unspecified."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        services: object,
        scorer: object,
        stdout: io.StringIO,
        stderr: io.StringIO,
    ) -> int: ...


@dataclass
class RecordingServices:
    calls: list[tuple[str, Mapping[str, object]]] = field(default_factory=list)

    def run(self, *, entity_id: str, as_of: str) -> Mapping[str, object]:
        self.calls.append(("run", {"entity_id": entity_id, "as_of": as_of}))
        return {
            "run_id": "run-2026-09-08-acme",
            "entity_id": entity_id,
            "sim_date": as_of,
            "status": "running",
        }

    def replay(self, *, scenario_id: str, days: int) -> Mapping[str, object]:
        self.calls.append(
            ("replay", {"scenario_id": scenario_id, "days": days})
        )
        return {
            "scenario_id": scenario_id,
            "days": days,
            "outcome": "completed",
            "semantic_digest": "sha256:deterministic-replay",
        }

    def status(self, *, run_id: str) -> Mapping[str, object]:
        self.calls.append(("status", {"run_id": run_id}))
        return {
            "run_id": run_id,
            "status": "completed",
            "coverage": {"checked": 7, "planned": 7},
            "unresolved_questions": [],
        }

    def explain_fact(self, *, fact_id: str) -> Mapping[str, object]:
        self.calls.append(("explain_fact", {"fact_id": fact_id}))
        return {
            "fact_id": fact_id,
            "evidence": [{"evidence_id": "ev-1", "span": [14, 29]}],
            "decisions": [{"decision_id": "dec-1", "outcome": "accept"}],
            "versions": [{"fact_version_id": "fv-1"}],
            "causes": [{"kind": "claim", "id": "claim-1"}],
        }

    def rebuild_graph(self, *, from_event: int) -> Mapping[str, object]:
        self.calls.append(("rebuild_graph", {"from_event": from_event}))
        return {"from_event": from_event, "projected_events": 12}


@dataclass
class RecordingScorer:
    calls: list[str] = field(default_factory=list)

    def score(self, *, run_artifact: str) -> Mapping[str, object]:
        self.calls.append(run_artifact)
        return {
            "metrics": {
                "evidence_presence_rate": {
                    "value": 1.0,
                    "tier": "T3",
                    "quadrant": "①",
                }
            },
            "failure_categories": ["resolution_abstention"],
            "n_cases": 9,
        }


def _public_main() -> CliMain:
    """Load the public surface at execution time so RED collection stays clean."""

    if importlib.util.find_spec("nodetrust_cli") is None:
        pytest.fail(
            "OPS-002 requires the public nodetrust_cli package and main entry point",
            pytrace=False,
        )

    module = importlib.import_module("nodetrust_cli")
    main = getattr(module, "main", None)
    if not callable(main):
        pytest.fail(
            "OPS-002 requires callable nodetrust_cli.main",
            pytrace=False,
        )
    return cast(CliMain, main)


def _invoke(
    argv: Sequence[str],
    *,
    services: RecordingServices | None = None,
    scorer: RecordingScorer | None = None,
) -> tuple[int, Mapping[str, Any] | None, str, RecordingServices, RecordingScorer]:
    selected_services = services or RecordingServices()
    selected_scorer = scorer or RecordingScorer()
    stdout = io.StringIO()
    stderr = io.StringIO()

    exit_code = _public_main()(
        argv,
        services=selected_services,
        scorer=selected_scorer,
        stdout=stdout,
        stderr=stderr,
    )

    rendered = stdout.getvalue()
    payload = json.loads(rendered) if rendered.strip() else None
    return exit_code, payload, stderr.getvalue(), selected_services, selected_scorer


def test_run_starts_one_bounded_entity_day_with_the_requested_world_date() -> None:
    exit_code, payload, stderr, services, scorer = _invoke(
        ["run", "--entity", "entity-acme", "--as-of", "2026-09-08"]
    )

    assert exit_code == 0
    assert stderr == ""
    assert services.calls == [
        (
            "run",
            {"entity_id": "entity-acme", "as_of": "2026-09-08"},
        )
    ]
    assert scorer.calls == []
    assert payload == {
        "run_id": "run-2026-09-08-acme",
        "entity_id": "entity-acme",
        "sim_date": "2026-09-08",
        "status": "running",
    }


def test_replay_runs_the_requested_scenario_for_an_explicit_bounded_day_count() -> None:
    exit_code, payload, stderr, services, scorer = _invoke(
        ["replay", "--scenario", "ownership-chain", "--days", "30"]
    )

    assert exit_code == 0
    assert stderr == ""
    assert services.calls == [
        ("replay", {"scenario_id": "ownership-chain", "days": 30})
    ]
    assert scorer.calls == []
    assert payload == {
        "scenario_id": "ownership-chain",
        "days": 30,
        "outcome": "completed",
        "semantic_digest": "sha256:deterministic-replay",
    }


def test_run_status_surfaces_completion_coverage_and_open_questions() -> None:
    exit_code, payload, stderr, services, scorer = _invoke(
        ["run", "status", "run-2026-09-08-acme"]
    )

    assert exit_code == 0
    assert stderr == ""
    assert services.calls == [
        ("status", {"run_id": "run-2026-09-08-acme"})
    ]
    assert scorer.calls == []
    assert payload == {
        "run_id": "run-2026-09-08-acme",
        "status": "completed",
        "coverage": {"checked": 7, "planned": 7},
        "unresolved_questions": [],
    }


def test_facts_explain_returns_the_full_provenance_chain() -> None:
    exit_code, payload, stderr, services, scorer = _invoke(
        ["facts", "explain", "fact-42"]
    )

    assert exit_code == 0
    assert stderr == ""
    assert services.calls == [("explain_fact", {"fact_id": "fact-42"})]
    assert scorer.calls == []
    assert payload == {
        "fact_id": "fact-42",
        "evidence": [{"evidence_id": "ev-1", "span": [14, 29]}],
        "decisions": [{"decision_id": "dec-1", "outcome": "accept"}],
        "versions": [{"fact_version_id": "fv-1"}],
        "causes": [{"kind": "claim", "id": "claim-1"}],
    }


def test_graph_rebuild_always_reprojects_from_event_zero() -> None:
    exit_code, payload, stderr, services, scorer = _invoke(
        ["graph", "rebuild"]
    )

    assert exit_code == 0
    assert stderr == ""
    assert services.calls == [("rebuild_graph", {"from_event": 0})]
    assert scorer.calls == []
    assert payload == {"from_event": 0, "projected_events": 12}


def test_eval_score_forwards_the_opaque_artifact_and_only_renders_aggregates() -> None:
    artifact = "/opaque/run-artifacts/run-17.json"
    exit_code, payload, stderr, services, scorer = _invoke(
        ["eval", "score", artifact]
    )

    assert exit_code == 0
    assert stderr == ""
    assert services.calls == []
    assert scorer.calls == [artifact]
    assert payload == {
        "metrics": {
            "evidence_presence_rate": {
                "value": 1.0,
                "tier": "T3",
                "quadrant": "①",
            }
        },
        "failure_categories": ["resolution_abstention"],
        "n_cases": 9,
    }
    assert set(payload) == {"metrics", "failure_categories", "n_cases"}


@pytest.mark.parametrize(
    ("argv", "expected_fragment"),
    [
        (["run", "--entity", "entity-acme"], "as-of"),
        (
            ["replay", "--scenario", "ownership-chain", "--days", "0"],
            "days",
        ),
    ],
)
def test_invalid_or_unbounded_requests_fail_without_calling_any_capability(
    argv: list[str], expected_fragment: str
) -> None:
    services = RecordingServices()
    scorer = RecordingScorer()
    exit_code, payload, stderr, _, _ = _invoke(
        argv, services=services, scorer=scorer
    )

    assert exit_code != 0
    assert payload is None
    assert expected_fragment in stderr.lower()
    assert services.calls == []
    assert scorer.calls == []
