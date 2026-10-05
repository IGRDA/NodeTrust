"""SCREEN-list entity-resolution contract for T184."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_resolution
from hypothesis import given, settings
from hypothesis import strategies as st


def test_t184_list_resolves_a_clear_strong_identifier_match() -> None:
    report = _resolve(
        items=[_item("clear", name="Northwind Holdings", lei="549300NWIND000000001")],
        candidates=[_candidate("entity-northwind", "Northwind Holdings", "549300NWIND000000001")],
    )

    assert report["results"] == [
        {
            "row_id": "clear",
            "decision": "merge",
            "entity_id": "entity-northwind",
            "evidence_ids": ["evidence-lei-northwind"],
        }
    ]


def test_t184_ambiguous_and_unmatched_rows_abstain_without_guessing() -> None:
    report = _resolve(
        items=[
            _item("ambiguous", name="Acme Ltd"),
            _item("unmatched", name="No Registry Record Inc."),
        ],
        candidates=[
            _candidate("entity-acme-us", "Acme Ltd", "549300ACMEUS00000001"),
            _candidate("entity-acme-uk", "Acme Ltd", "549300ACMEUK00000001"),
        ],
    )

    assert report["results"] == [
        {"row_id": "ambiguous", "decision": "abstain", "reason": "ambiguous"},
        {"row_id": "unmatched", "decision": "abstain", "reason": "unmatched"},
    ]
    assert report["review_case_row_ids"] == ["ambiguous", "unmatched"]


def test_t184_malformed_rows_are_rejected_without_discarding_valid_list_results() -> None:
    report = _resolve(
        items=[
            {"row_id": "malformed", "name": "", "identifiers": []},
            _item("clear", name="Northwind Holdings", lei="549300NWIND000000001"),
        ],
        candidates=[_candidate("entity-northwind", "Northwind Holdings", "549300NWIND000000001")],
    )

    assert report["results"] == [
        {"row_id": "malformed", "decision": "invalid", "reason": "missing_identity_input"},
        {
            "row_id": "clear",
            "decision": "merge",
            "entity_id": "entity-northwind",
            "evidence_ids": ["evidence-lei-northwind"],
        },
    ]


def test_t184_duplicate_rows_resolve_independently_without_creating_a_new_merge() -> None:
    repeated = _item("northwind-copy", name="Northwind Holdings", lei="549300NWIND000000001")
    report = _resolve(
        items=[
            _item("northwind-original", name="Northwind Holdings", lei="549300NWIND000000001"),
            repeated,
        ],
        candidates=[_candidate("entity-northwind", "Northwind Holdings", "549300NWIND000000001")],
    )

    results = _results(report)
    assert [result["entity_id"] for result in results] == [
        "entity-northwind",
        "entity-northwind",
    ]
    assert report["created_entity_ids"] == []
    assert report["merge_pairs"] == []


@settings(max_examples=12)
@given(name=st.text(min_size=1, max_size=40).filter(str.strip))
def test_t184_name_only_similarity_never_authorizes_a_merge(name: str) -> None:
    report = _resolve(
        items=[_item("name-only", name=name)],
        candidates=[_candidate("same-name", name, "549300SAME000000001")],
    )

    assert report["results"] == [
        {"row_id": "name-only", "decision": "abstain", "reason": "name_only"}
    ]
    assert report["merge_pairs"] == []


def _resolve(
    *,
    items: Sequence[Mapping[str, object]],
    candidates: Sequence[Mapping[str, object]],
) -> Mapping[str, object]:
    resolver = getattr(nodetrust_resolution, "resolve_screen_list", None)
    assert callable(resolver), "T184 requires public SCREEN-list resolution"
    report = resolver(items=items, candidates=candidates)
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _results(report: Mapping[str, object]) -> list[Mapping[str, object]]:
    raw_results = report["results"]
    assert isinstance(raw_results, Sequence)
    results: list[Mapping[str, object]] = []
    for raw_result in raw_results:
        assert isinstance(raw_result, Mapping)
        results.append(cast(Mapping[str, object], raw_result))
    return results


def _item(row_id: str, *, name: str, lei: str | None = None) -> dict[str, object]:
    identifiers: list[dict[str, str]] = []
    if lei is not None:
        identifiers.append({"namespace": "lei", "value": lei})
    return {"row_id": row_id, "name": name, "identifiers": identifiers}


def _candidate(entity_id: str, name: str, lei: str) -> dict[str, object]:
    return {
        "entity_id": entity_id,
        "name": name,
        "identifiers": [{"namespace": "lei", "value": lei}],
        "evidence_ids": ["evidence-lei-northwind"],
    }
