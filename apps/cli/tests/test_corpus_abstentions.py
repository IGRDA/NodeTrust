"""BEH-043 / DOM-002: a name-only overlap or a vague relation is a ReviewCase, not an edge.

The live cached OFAC excerpt does not happen to share a name with any company in the curated
manifest, so the mechanism that makes `unresolved_candidate` non-zero has never been exercised
against real data. This drives it directly: a synthetic GLEIF company sharing an OFAC party's
name, with no shared identifier, must produce an `ambiguous_identity` ReviewCase and neither a
fact nor a designation — exactly BEH-043's bar. The excerpt's own `Associate Of` relation proves
the `conflicting_claim` path the same way, over real OFAC data.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from nodetrust_cli.corpus import CorpusFetcher, build_corpus_batch, company_ref

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
GLEIF_TEMPLATE = REPOSITORY_ROOT / "packages/sources/fixtures/corpus/gleif/delta/apple-parent-retained.json"
OFAC_EXCERPT = REPOSITORY_ROOT / "packages/sources/fixtures/corpus/ofac/sdn-advanced-excerpt.xml"

_TEMPLATE_LEI = "HWUPKR0MPOU8FGXBT394"
_TEMPLATE_NAME = "Apple Inc."

# profile 18222 in the committed excerpt: a Company with no LEI at all.
OVERLAP_NAME = "Car Care Center"
OVERLAP_LEI = "TESTCARECARECENTRR26"  # ISO 17442 checksum-valid, unrelated to any real registrant


def _synthetic_gleif_document() -> bytes:
    """A surgical substitution on the retained bytes, never a re-serialization.

    The extractor resolves every field by finding its exact byte span in the document handed
    to it; round-tripping through `json.loads`/`json.dumps` reformats the file and breaks that
    span search on fields this test never touches. A same-length LEI swap and a name swap
    leave every other byte, including the pointer structure, exactly where it was.
    """

    text = GLEIF_TEMPLATE.read_bytes()
    assert len(_TEMPLATE_LEI) == len(OVERLAP_LEI), "the substitute LEI must be the same length"
    text = text.replace(_TEMPLATE_LEI.encode("utf-8"), OVERLAP_LEI.encode("utf-8"))
    text = text.replace(_TEMPLATE_NAME.encode("utf-8"), OVERLAP_NAME.encode("utf-8"))
    return text


def _fetch(name: str, url: str, accept: str) -> bytes:
    if name == f"gleif.{OVERLAP_LEI}.json":
        return _synthetic_gleif_document()
    if name == "ofac.sdn-advanced.xml":
        return OFAC_EXCERPT.read_bytes()
    raise OSError(f"{name} is out of scope for this fixture")


MANIFEST: dict[str, Any] = {
    "corpus_version": "abstention-test",
    "defaults": {"child_depth": 1, "child_budget": 0, "relations": []},
    "group": [
        {"id": "overlap", "lei": OVERLAP_LEI, "name": OVERLAP_NAME, "child_budget": 0},
    ],
}


def test_a_name_only_sanctions_overlap_produces_a_review_case_and_no_fact() -> None:
    batch, counts = build_corpus_batch(MANIFEST, fetch=cast(CorpusFetcher, _fetch))

    ofac_counts = cast(dict[str, int], counts["ofac"])
    assert ofac_counts["unresolved_candidates"] >= 1

    overlap_ref = company_ref(OVERLAP_LEI)
    assert overlap_ref in batch.entities

    ambiguous_cases = [
        case for case in batch.review_cases.values() if case["case_type"] == "ambiguous_identity"
    ]
    assert ambiguous_cases, "the overlap must be reported as a ReviewCase"
    case = ambiguous_cases[0]
    assert overlap_ref in cast(list[str], case["candidate_refs"])
    assert case["status"] == "open"
    assert "No shared stable identifier" in cast(str, case["reason"])
    assert len(cast(list[str], case["evidence_ids"])) >= 1

    # BEH-043's whole point: no designation drawn from the name match alone. The company's own
    # GLEIF-sourced facts (its real parent relationships) are unrelated and must still stand.
    designations_touching_overlap = [
        fact for fact in batch.facts.values()
        if fact["predicate"] == "DESIGNATED_BY"
        and (fact["subject_id"] == overlap_ref or fact["object_id"] == overlap_ref)
    ]
    assert designations_touching_overlap == []


def test_the_vague_associate_of_relation_produces_a_conflicting_claim_case() -> None:
    batch, counts = build_corpus_batch(MANIFEST, fetch=cast(CorpusFetcher, _fetch))

    ofac_counts = cast(dict[str, int], counts["ofac"])
    assert ofac_counts["excluded_relationships"] >= 1

    vague_cases = [
        case for case in batch.review_cases.values() if case["case_type"] == "conflicting_claim"
    ]
    assert vague_cases, "OFAC's 'Associate Of' must be reported, not silently dropped"
    case = vague_cases[0]
    assert case["status"] == "open"
    assert "vague association" in cast(str, case["reason"])
    assert cast(dict[str, object], case["metadata"])["relation_label"] == "Associate Of"

    # No relation predicate anywhere in the batch may itself be a vague one.
    assert all(
        fact["predicate"] != "ASSOCIATE_OF" for fact in batch.facts.values()
    )


def test_review_cases_are_idempotent_across_a_repeated_seed() -> None:
    first, _ = build_corpus_batch(MANIFEST, fetch=cast(CorpusFetcher, _fetch))
    second, _ = build_corpus_batch(MANIFEST, fetch=cast(CorpusFetcher, _fetch))

    assert set(first.review_cases.keys()) == set(second.review_cases.keys())
