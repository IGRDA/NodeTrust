"""Property tests for how research findings become database claims."""

from collections.abc import Mapping
from typing import Any

from hypothesis import given
from hypothesis import strategies as st
from nodetrust_orchestration.knowledge import evidence_reference
from nodetrust_worker.production_ports import _AdjudicatingCommitPort
from nodetrust_worker.workbench_ingestion import _REQUIRED_QUALIFIERS, _missing_qualifiers

SPAN = st.tuples(st.integers(0, 10_000), st.integers(1, 500)).map(lambda p: (p[0], p[0] + p[1]))
RUN = st.uuids().map(str)


@given(document=st.uuids().map(str), span=SPAN, first=RUN, second=RUN)
def test_each_preparation_gets_its_own_evidence_identity(
    document: str, span: tuple[int, int], first: str, second: str
) -> None:
    # An undone batch keeps its evidence for audit, so a new preparation must never reuse it.
    one = evidence_reference(document, *span, ingestion_run_id=first)
    assert one == evidence_reference(document, *span, ingestion_run_id=first)
    assert (one == evidence_reference(document, *span, ingestion_run_id=second)) is (first == second)


QUALIFIER_VALUE = st.one_of(st.none(), st.just(""), st.just("  "), st.text(min_size=1, max_size=12))


@given(
    predicate=st.sampled_from([*_REQUIRED_QUALIFIERS, "OFFICER_OF", "OWNS"]),
    values=st.dictionaries(
        st.sampled_from(sorted({key for keys in _REQUIRED_QUALIFIERS.values() for key in keys})),
        QUALIFIER_VALUE,
    ),
    evidence=st.lists(st.uuids().map(str), min_size=1, max_size=3),
)
def test_required_qualifiers_are_filled_only_from_provenance_and_never_overwritten(
    predicate: str, values: dict[str, Any], evidence: list[str]
) -> None:
    claim: dict[str, Any] = {"predicate": predicate, "qualifiers": dict(values), "evidence_ids": evidence}
    missing = _missing_qualifiers(claim)
    required = _REQUIRED_QUALIFIERS.get(predicate, ())
    assert set(missing) <= set(required)
    for key in required:
        stated = str(values.get(key) or "").strip()
        if stated:
            assert claim["qualifiers"][key] == values[key]  # a stated value is kept as is
            assert key not in missing
        elif key == "transaction_reference":
            assert claim["qualifiers"][key] == evidence[0]  # the cited passage identifies it
        else:
            assert key in missing  # anything else only the source could have said
    untouched = {key: value for key, value in claim["qualifiers"].items() if key not in required}
    assert untouched == {key: value for key, value in values.items() if key not in required}


@given(latest=st.integers(1, 10_000))
def test_an_undone_fact_always_continues_after_its_latest_version(latest: int) -> None:
    fact = "11111111-1111-4111-8111-111111111111"

    def adjudicate(**_: Any) -> Mapping[str, object]:
        return {"fact_projections": [{"fact_id": fact, "version_no": 1, "change_op": "create"}]}

    port = _AdjudicatingCommitPort(
        judge=object(),
        commit_port=object(),  # type: ignore[arg-type]
        fact_state=lambda _: {"max_version": latest, "current": None},
    )
    port._adjudicate_model_claim = adjudicate  # type: ignore[method-assign]
    result = port._against_known_facts(
        adjudicate(), verified_claimset=object(), payload={}, claim={}, evidence=[], traced_judge=None
    )
    projections = result["fact_projections"]
    assert isinstance(projections, list)
    assert [p["version_no"] for p in projections] == [latest + 1]
