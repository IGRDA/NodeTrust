"""ADR-0061: GLEIF register records are extracted without a model call."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from nodetrust_sources.gleif import extract_structured_gleif

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/gleif-bloomberg.json"


def test_gleif_extraction_is_deterministic_evidence_backed_and_preserves_unknowns() -> None:
    document = FIXTURE.read_bytes()
    first = extract_structured_gleif(document)
    second = extract_structured_gleif(document)
    assert first == second
    result = cast(dict[str, Any], first)
    assert result["entities"] == [{"lei": "5493001KJTIIGC8Y1R12", "jurisdiction": "US", "status": "ACTIVE"}]
    aliases = cast(list[dict[str, Any]], result["aliases"])
    assert aliases[0]["text"] == "Bloomberg Finance L.P."
    assert aliases[0]["pointer"] == "/data/attributes/entity/legalName/name"
    span = cast(dict[str, int], aliases[0]["span"])
    assert document[span["start"] : span["end"]] == b'"Bloomberg Finance L.P."'
    relationships = cast(list[dict[str, Any]], result["relationships"])
    # ADR-0064: predicates are the registered CTR-003 ids, and `fact_versions.predicate` now
    # carries a foreign key to the registry, so a lowercase storage key would not commit.
    assert {relationship["predicate"] for relationship in relationships} == {
        "DIRECT_PARENT_OF",
        "ULTIMATE_PARENT_OF",
    }
    assert all("percentage" not in relationship for relationship in relationships)
    assert all(relationship["percentage_unknown_reason"] for relationship in relationships)
    assert result["extraction_method"] == "gleif-json-pointer-v1"
