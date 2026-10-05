"""T051/T055: real-run public metric assembly with mandatory tier/quadrant/config/dataset tags."""

from __future__ import annotations

import pytest
from nodetrust_evals import EvaluationContractError, assemble_real_run_records

_RUN_ID = "11111111-1111-4111-8111-111111111111"
_CONFIG_HASH = "a" * 64
_DATASET_VERSION = "gleif-edgar-ofac-v2"


def _claim(claim_id: str, *, extractor_provider: str = "OpenAI") -> dict[str, object]:
    return {"claim_id": claim_id, "extractor_provider": extractor_provider}


def _decision(claim_id: str, *, judge_provider: str = "Anthropic") -> dict[str, object]:
    return {"claim_id": claim_id, "adjudicator_model": {"provider": judge_provider}}


def _fact(status: str) -> dict[str, object]:
    return {"status": status}


def _records(**kwargs: object) -> tuple[dict[str, object], ...]:
    return assemble_real_run_records(
        run_id=_RUN_ID,
        config_hash=_CONFIG_HASH,
        dataset_version=_DATASET_VERSION,
        claims=kwargs.get("claims", ()),  # type: ignore[arg-type]
        decision_events=kwargs.get("decision_events", ()),  # type: ignore[arg-type]
        fact_versions=kwargs.get("fact_versions", ()),  # type: ignore[arg-type]
    )


def test_every_record_carries_run_config_and_dataset_dimensions_plus_tier_and_quadrant() -> None:
    records = _records(
        claims=[_claim("c1")],
        decision_events=[_decision("c1")],
        fact_versions=[_fact("accepted")],
    )

    assert len(records) == 3
    for record in records:
        assert record["dimensions"] == {
            "run_id": _RUN_ID,
            "config_hash": _CONFIG_HASH,
            "dataset_version": _DATASET_VERSION,
        }
        assert record["tier"] in {"T0", "T1", "T2", "T3"}
        assert record["quadrant"] in {"①", "②", "③", "④"}


def test_a_clean_run_has_zero_bijection_violations_and_zero_provider_collisions() -> None:
    records = _records(
        claims=[_claim("c1"), _claim("c2")],
        decision_events=[_decision("c1"), _decision("c2")],
        fact_versions=[_fact("accepted"), _fact("accepted")],
    )
    by_name = {record["name"]: record for record in records}

    assert by_name["real_run_claim_decision_bijection_violations"]["value"] == 0.0
    assert by_name["real_run_judge_extractor_provider_collisions"]["value"] == 0.0
    assert by_name["real_run_accepted_fact_count"]["value"] == 2.0


def test_a_claim_missing_its_decision_is_a_bijection_violation() -> None:
    records = _records(claims=[_claim("c1")], decision_events=[])
    by_name = {record["name"]: record for record in records}

    assert by_name["real_run_claim_decision_bijection_violations"]["value"] == 1.0


def test_a_claim_with_two_decisions_is_also_a_bijection_violation() -> None:
    records = _records(
        claims=[_claim("c1")],
        decision_events=[_decision("c1"), _decision("c1", judge_provider="Mistral")],
    )
    by_name = {record["name"]: record for record in records}

    assert by_name["real_run_claim_decision_bijection_violations"]["value"] == 1.0


def test_a_judge_sharing_the_extractors_provider_is_a_real_collision() -> None:
    records = _records(
        claims=[_claim("c1", extractor_provider="Mistral")],
        decision_events=[_decision("c1", judge_provider="mistral")],
    )
    by_name = {record["name"]: record for record in records}

    assert by_name["real_run_judge_extractor_provider_collisions"]["value"] == 1.0


def test_retired_and_superseded_facts_are_not_counted_as_accepted() -> None:
    records = _records(fact_versions=[_fact("accepted"), _fact("retired"), _fact("superseded")])
    by_name = {record["name"]: record for record in records}

    assert by_name["real_run_accepted_fact_count"]["value"] == 1.0


@pytest.mark.parametrize(
    "config_hash",
    ["", "not-hex", "a" * 63, "A" * 64],
)
def test_a_malformed_config_hash_is_refused(config_hash: str) -> None:
    with pytest.raises(EvaluationContractError):
        assemble_real_run_records(
            run_id=_RUN_ID,
            config_hash=config_hash,
            dataset_version=_DATASET_VERSION,
            claims=(),
            decision_events=(),
            fact_versions=(),
        )
