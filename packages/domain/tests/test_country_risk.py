from typing import Any

from nodetrust_domain.country_risk import country_signals


def test_indirect_country_signal_preserves_path_without_transferring_rating() -> None:
    nodes = [
        {"entity_ref": "a", "jurisdiction": "ES", "label_evidence_id": "ea"},
        {"entity_ref": "b", "jurisdiction": "CN", "label_evidence_id": "eb"},
        {"entity_ref": "c", "jurisdiction": "RU", "label_evidence_id": "ec"},
    ]
    edges = [
        {
            "fact_id": "f1",
            "from_entity_ref": "a",
            "to_entity_ref": "b",
            "predicate": "SUPPLIES",
            "evidence_ids": ["e1"],
        },
        {
            "fact_id": "f2",
            "from_entity_ref": "b",
            "to_entity_ref": "c",
            "predicate": "OWNS",
            "evidence_ids": ["e2"],
        },
    ]
    result = country_signals(
        "a",
        nodes,
        edges,
        [
            {"country_code": "CN", "level": "yellow", "reason": "Policy"},
            {"country_code": "RU", "level": "red", "reason": "Policy"},
        ],
    )
    assert result[0]["level"] == "unrated"
    assert result[0]["connection"] == "direct"
    assert result[1]["connection"] == result[2]["connection"] == "indirect"
    assert result[2]["fact_ids"] == ["f1", "f2"]
    assert result[2]["evidence_ids"] == ["e1", "e2", "ec"]


def test_unproven_edges_shared_jurisdictions_and_missing_evidence_do_not_create_paths() -> None:
    nodes = [{"entity_ref": "b", "jurisdiction": "RU", "label_evidence_id": "eb"}]
    edge: dict[str, Any] = {
        "fact_id": "f",
        "from_entity_ref": "a",
        "to_entity_ref": "b",
        "predicate": "DESIGNATED_BY",
        "evidence_ids": ["e"],
    }
    assert country_signals("a", nodes, [edge], []) == []
    edge.update(predicate="SUPPLIES", evidence_ids=[])
    assert country_signals("a", nodes, [edge], []) == []
    assert country_signals("b", [{"entity_ref": "b", "jurisdiction": "RU"}], [], []) == []


def test_country_ties_keep_basis_and_evidence_and_cycles_are_bounded() -> None:
    edges = [
        {
            "fact_id": "f",
            "from_entity_ref": "a",
            "to_entity_ref": "cn",
            "predicate": "HAS_COUNTRY_TIE",
            "evidence_ids": ["e"],
            "qualifiers": {"country_code": "CN", "country_basis": "headquarters"},
        },
    ]
    result = country_signals("a", [], edges, [])
    assert len(result) == 1
    assert result[0]["basis"] == "headquarters"
    assert result[0]["evidence_ids"] == ["e"]
    assert result[0]["level"] == "unrated"
    assert country_signals("cn", [], edges, []) == []
