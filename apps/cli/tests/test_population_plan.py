from datetime import date
from pathlib import Path
from typing import Any

import pytest
from nodetrust_cli.populate_history import apply_plan, build_plan


def test_undated_sources_are_gaps_not_invented_history() -> None:
    plan = build_plan(
        {"document": [{"locator": "https://example.com"}]}, date(2020, 1, 1), date(2025, 1, 1)
    )
    assert plan["documents_count"] == 0
    assert len(plan["coverage_gaps"]) == 1


def test_population_components_resume_without_duplicate_submission(tmp_path: Path) -> None:
    plan = build_plan(
        {"document": [{"locator": "https://example.com/a", "published_at": "2024-06-01"}]},
        date(2024, 1, 1),
        date(2025, 1, 1),
    )
    calls: list[dict[str, Any]] = []

    def submit(request: dict[str, Any]) -> dict[str, Any]:
        calls.append(request)
        return {"run_id": "example", "status": "queued"}

    for _ in range(2):
        apply_plan(
            plan,
            submit,
            checkpoint=tmp_path / "checkpoint.json",
            max_documents=20,
            model_id="a",
            judge_model_id="b",
            max_cost_usd=None,
        )
    assert len(calls) == 1
    assert calls[0]["output_mode"] == "ingest"


def test_invalid_interval_refused() -> None:
    with pytest.raises(ValueError):
        build_plan({}, date(2025, 1, 1), date(2024, 1, 1))
