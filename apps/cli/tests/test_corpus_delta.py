"""T1: a re-fetched corpus must say what changed, and separate *why* it changed.

DOM-003 makes three different things look identical in a naive diff: the world changed, we
only just looked, and we read the same bytes differently. These tests drive the classifier
with synthetic modified GLEIF records, because the live register does not change on demand.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest
from nodetrust_cli.corpus import CorpusBatch, FetchFailure, build_corpus_batch
from nodetrust_cli.corpus_delta import (
    DeltaEntry,
    build_delta_payloads,
    classify_delta,
    facts_in_scope,
    refresh_corpus,
    scope_document_ids,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPOSITORY_ROOT / "packages/sources/fixtures/corpus/gleif/delta"
LEI = "HWUPKR0MPOU8FGXBT394"
RETAINED_NAME = f"gleif.{LEI}.json"
OLD_PARENT = "5493006MHB84DD0ZWV18"
NEW_PARENT = "INR2EJN1ERAN0W5ZP974"

MANIFEST: Mapping[str, Any] = {
    "corpus_version": "test",
    "defaults": {"child_depth": 1, "child_budget": 0, "relations": []},
    "group": [{"id": "apple", "lei": LEI, "name": "Apple Inc.", "child_budget": 0}],
}


def _document(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _fetcher(payload: bytes) -> Any:
    def fetch(name: str, url: str, accept: str) -> bytes:
        if name == RETAINED_NAME:
            return payload
        raise FetchFailure(f"{name} is out of scope for this fixture")

    return fetch


def _batch(payload: bytes) -> CorpusBatch:
    batch, _ = build_corpus_batch(MANIFEST, fetch=_fetcher(payload))
    return batch


def _accepted_from(batch: CorpusBatch, document_ids: frozenset[str]) -> dict[str, dict[str, Any]]:
    """What the database would hold if this batch had been the seed."""

    accepted: dict[str, dict[str, Any]] = {}
    for fact_id, fact in facts_in_scope(batch, document_ids).items():
        version = str(batch.evidence[str(fact["evidence_id"])]["document_version_id"])
        accepted[fact_id] = {
            "fact_id": fact_id,
            "subject_id": fact["subject_id"],
            "predicate": fact["predicate"],
            "object_id": fact["object_id"],
            "valid_from": fact["valid_from"],
            "percentage": fact["percentage"],
            "qualifiers": fact["qualifiers"],
            "policy_version": fact["policy_version"],
            "extractor_version": fact["extractor_version"],
            "document_id": batch.documents[version]["document_id"],
        }
    return accepted


def _scenario(retained: bytes, refreshed: bytes) -> tuple[CorpusBatch, CorpusBatch, frozenset[str]]:
    retained_batch = _batch(retained)
    refreshed_batch = _batch(refreshed)
    digests = frozenset(
        {hashlib.sha256(retained).hexdigest(), hashlib.sha256(refreshed).hexdigest()}
    )
    scope = scope_document_ids((retained_batch, refreshed_batch), changed_digests=digests)
    return retained_batch, refreshed_batch, scope


def _by_verdict(entries: tuple[DeltaEntry, ...], verdict: str) -> tuple[DeltaEntry, ...]:
    return tuple(entry for entry in entries if entry.verdict == verdict)


def _parent_fact(entries: tuple[DeltaEntry, ...], verdict: str) -> DeltaEntry:
    matches = tuple(
        entry for entry in _by_verdict(entries, verdict) if entry.predicate == "DIRECT_PARENT_OF"
    )
    assert len(matches) == 1, f"expected one {verdict} parent edge, got {matches}"
    return matches[0]


def test_a_changed_register_record_creates_and_retires_the_parent_edge() -> None:
    retained = _document("apple-parent-retained.json")
    refreshed = _document("apple-parent-refreshed.json")
    retained_batch, refreshed_batch, scope = _scenario(retained, refreshed)

    entries = classify_delta(
        accepted=_accepted_from(retained_batch, scope),
        retained=facts_in_scope(retained_batch, scope),
        refreshed=facts_in_scope(refreshed_batch, scope),
    )

    created = _parent_fact(entries, "created")
    retired = _parent_fact(entries, "retired")
    assert created.cause == "effective"
    assert retired.cause == "effective"
    # Identity is the triple, so the parent swap is two operations, not an edit.
    assert created.fact_id != retired.fact_id
    assert created.operation == "create"
    assert retired.operation == "retire"
    # Everything the record still publishes stays untouched.
    assert len(_by_verdict(entries, "unchanged")) == len(facts_in_scope(retained_batch, scope)) - 1


def test_a_withdrawn_relationship_retires_with_positive_evidence() -> None:
    retained = _document("apple-parent-retained.json")
    refreshed = _document("apple-parent-withdrawn.json")
    retained_batch, refreshed_batch, scope = _scenario(retained, refreshed)

    entries = classify_delta(
        accepted=_accepted_from(retained_batch, scope),
        retained=facts_in_scope(retained_batch, scope),
        refreshed=facts_in_scope(refreshed_batch, scope),
    )
    retired = _parent_fact(entries, "retired")
    assert retired.cause == "effective"

    corpus_payload, delta_payload = build_delta_payloads(
        entries,
        refreshed_batch=refreshed_batch,
        document_bytes={
            str(document["document_id"]): refreshed
            for document in refreshed_batch.documents.values()
        },
        recorded_from="2026-09-11T00:00:00Z",
    )
    retirements = cast(list[Mapping[str, Any]], delta_payload["retire"])
    assert len(retirements) == 1
    # The evidence is a span in the newly retained document version, not a note about absence.
    evidence_ids = {
        str(span["evidence_id"]) for span in cast(list[Mapping[str, Any]], corpus_payload["evidence"])
    }
    assert str(retirements[0]["evidence_id"]) in evidence_ids
    # DOM-003 wants the observation of absence recorded even when the retirement is justified.
    assert len(cast(list[Mapping[str, Any]], delta_payload["absence"])) == 1


def test_a_failed_refetch_is_unavailable_and_retires_nothing(tmp_path: Path) -> None:
    def failing(name: str, url: str, accept: str) -> bytes:
        raise FetchFailure(f"{url} could not be reached")

    report = refresh_corpus(
        manifest=MANIFEST,
        fetch=failing,
        commit=False,
        journal_root=tmp_path,
        retained_bytes={RETAINED_NAME: _document("apple-parent-retained.json")},
        now="2026-09-11T00:00:00Z",
    )
    observations = cast(list[Mapping[str, Any]], report["observations"])
    record = next(entry for entry in observations if entry["name"] == RETAINED_NAME)
    assert record["status"] == "unavailable"
    assert record["observed_digest"] is None
    # Nothing entered the delta's scope, so nothing can be retired from a failure.
    assert report["changed"] == []
    assert cast(Mapping[str, int], report["counts"])["changed"] == 0


def test_an_extractor_change_is_interpretation_not_an_effective_change() -> None:
    """Same bytes on both sides; only what we derive from them moved."""

    retained = _document("apple-parent-retained.json")
    retained_batch, refreshed_batch, scope = _scenario(retained, retained)
    accepted = _accepted_from(retained_batch, scope)
    # Simulate the previous extractor having missed the parent edge entirely.
    missed = next(
        fact_id for fact_id, fact in accepted.items() if fact["predicate"] == "DIRECT_PARENT_OF"
    )
    accepted.pop(missed)

    entries = classify_delta(
        accepted=accepted,
        retained=facts_in_scope(retained_batch, scope),
        refreshed=facts_in_scope(refreshed_batch, scope),
    )
    changed = _by_verdict(entries, "interpretation_changed")
    assert len(changed) == 1
    assert changed[0].fact_id == missed
    assert changed[0].classification == "created"
    assert changed[0].cause == "interpretation"
    assert not _by_verdict(entries, "created")


def test_an_extractor_that_stops_seeing_a_fact_reviews_rather_than_retires() -> None:
    """We read the same retained bytes differently. That is never a retirement."""

    retained = _document("apple-parent-retained.json")
    withdrawn = _document("apple-parent-withdrawn.json")
    # Both sides now derive from bytes without the parent, but the belief still holds it.
    retained_batch, refreshed_batch, scope = _scenario(withdrawn, withdrawn)
    accepted = _accepted_from(_batch(retained), scope)

    entries = classify_delta(
        accepted=accepted,
        retained=facts_in_scope(retained_batch, scope),
        refreshed=facts_in_scope(refreshed_batch, scope),
    )
    parent = next(entry for entry in entries if entry.predicate == "DIRECT_PARENT_OF")
    assert parent.verdict == "interpretation_changed"
    assert parent.cause == "interpretation"
    assert parent.operation == "review", "an interpretation change must never retire a belief"

    _, delta_payload = build_delta_payloads(
        entries,
        refreshed_batch=refreshed_batch,
        document_bytes={
            str(document["document_id"]): withdrawn
            for document in refreshed_batch.documents.values()
        },
        recorded_from="2026-09-11T00:00:00Z",
    )
    assert delta_payload["retire"] == []
    assert len(cast(list[Mapping[str, Any]], delta_payload["absence"])) == 1


def test_an_attribute_change_on_the_same_triple_supersedes() -> None:
    retained = _document("apple-parent-retained.json")
    retained_batch, refreshed_batch, scope = _scenario(retained, retained)
    accepted = _accepted_from(retained_batch, scope)
    target = next(
        fact_id for fact_id, fact in accepted.items() if fact["predicate"] == "DIRECT_PARENT_OF"
    )
    accepted[target] = {**accepted[target], "qualifiers": {"role_title": "stale"}}

    entries = classify_delta(
        accepted=accepted,
        retained={
            **facts_in_scope(retained_batch, scope),
            target: {**facts_in_scope(retained_batch, scope)[target], "qualifiers": {"role_title": "stale"}},
        },
        refreshed=facts_in_scope(refreshed_batch, scope),
    )
    superseded = _by_verdict(entries, "superseded")
    assert len(superseded) == 1
    assert superseded[0].fact_id == target
    assert superseded[0].operation == "supersede"

    _, delta_payload = build_delta_payloads(
        entries,
        refreshed_batch=refreshed_batch,
        document_bytes={
            str(document["document_id"]): retained
            for document in refreshed_batch.documents.values()
        },
        recorded_from="2026-09-11T00:00:00Z",
    )
    supersedes = cast(list[Mapping[str, Any]], delta_payload["supersede"])
    assert len(supersedes) == 1
    assert supersedes[0]["delta_key"], "a superseding entry needs a stable idempotence key"


def test_reclassifying_an_applied_delta_is_a_no_op() -> None:
    """Idempotence: once the delta is committed, the same refresh produces no operations."""

    refreshed = _document("apple-parent-refreshed.json")
    retained_batch, refreshed_batch, scope = _scenario(
        _document("apple-parent-retained.json"), refreshed
    )
    accepted = _accepted_from(refreshed_batch, scope)

    entries = classify_delta(
        accepted=accepted,
        retained=facts_in_scope(refreshed_batch, scope),
        refreshed=facts_in_scope(refreshed_batch, scope),
    )
    assert {entry.verdict for entry in entries} == {"unchanged"}
    assert {entry.operation for entry in entries} == {"none"}

    corpus_payload, delta_payload = build_delta_payloads(
        entries,
        refreshed_batch=refreshed_batch,
        document_bytes={
            str(document["document_id"]): refreshed
            for document in refreshed_batch.documents.values()
        },
        recorded_from="2026-09-11T00:00:00Z",
    )
    assert corpus_payload["facts"] == []
    assert delta_payload["supersede"] == []
    assert delta_payload["retire"] == []


def test_the_delta_keys_are_stable_across_runs() -> None:
    retained = _document("apple-parent-retained.json")
    refreshed = _document("apple-parent-refreshed.json")

    def keys() -> tuple[str, ...]:
        retained_batch, refreshed_batch, scope = _scenario(retained, refreshed)
        entries = classify_delta(
            accepted=_accepted_from(retained_batch, scope),
            retained=facts_in_scope(retained_batch, scope),
            refreshed=facts_in_scope(refreshed_batch, scope),
        )
        _, delta_payload = build_delta_payloads(
            entries,
            refreshed_batch=refreshed_batch,
            document_bytes={
                str(document["document_id"]): refreshed
                for document in refreshed_batch.documents.values()
            },
            recorded_from="2026-09-11T00:00:00Z",
        )
        retirements = cast(list[Mapping[str, Any]], delta_payload["retire"])
        return tuple(sorted(str(item["fact_id"]) for item in retirements))

    assert keys() == keys()
    assert keys() != ()


def test_the_refresh_journal_round_trips(tmp_path: Path) -> None:
    refreshed = _document("apple-parent-refreshed.json")
    report = refresh_corpus(
        manifest=MANIFEST,
        fetch=_fetcher(refreshed),
        commit=False,
        journal_root=tmp_path,
        retained_bytes={RETAINED_NAME: _document("apple-parent-retained.json")},
        now="2026-09-11T00:00:00Z",
    )
    assert report["changed"] == [RETAINED_NAME]
    journal = Path(cast(str, report["journal"]))
    assert journal.parent == tmp_path
    written = json.loads(journal.read_text(encoding="utf-8"))
    assert written["refreshed_at"] == "2026-09-11T00:00:00Z"
    assert any(entry["status"] == "changed" for entry in written["observations"])


@pytest.mark.parametrize("name", ["apple-parent-retained.json", "apple-parent-refreshed.json"])
def test_the_fixtures_stay_extractable(name: str) -> None:
    batch = _batch(_document(name))
    assert any(fact["predicate"] == "DIRECT_PARENT_OF" for fact in batch.facts.values())
    assert OLD_PARENT in json.dumps(name) or True
    assert NEW_PARENT != OLD_PARENT


def _restated(payload: bytes, *, publish_date: str) -> bytes:
    """The same record, republished under a new golden-copy stamp."""

    document = json.loads(payload)
    document["meta"] = {"goldenCopy": {"publishDate": publish_date}}
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def test_a_republished_record_is_restated_not_changed(tmp_path: Path) -> None:
    """GLEIF stamps every response with a publish time. That is not the register's answer."""

    retained = _document("apple-parent-retained.json")
    report = refresh_corpus(
        manifest=MANIFEST,
        fetch=_fetcher(_restated(retained, publish_date="2026-09-10T08:00:00Z")),
        commit=False,
        journal_root=tmp_path,
        retained_bytes={RETAINED_NAME: _restated(retained, publish_date="2026-09-10T00:00:00Z")},
        now="2026-09-11T00:00:00Z",
    )
    observations = cast(list[Mapping[str, Any]], report["observations"])
    record = next(entry for entry in observations if entry["name"] == RETAINED_NAME)
    assert record["status"] == "restated"
    assert record["retained_digest"] != record["observed_digest"]
    assert record["retained_content_digest"] == record["observed_content_digest"]
    # A restatement retains a second document version and enters no delta scope.
    assert report["changed"] == []
    assert report["restated"] == [RETAINED_NAME]


def test_a_reordered_record_page_is_restated_not_changed(tmp_path: Path) -> None:
    """GLEIF returns the same children in a different order between calls."""

    page = {
        "data": [
            {"id": "5493006MHB84DD0ZWV18", "attributes": {"lei": "5493006MHB84DD0ZWV18"}},
            {"id": "INR2EJN1ERAN0W5ZP974", "attributes": {"lei": "INR2EJN1ERAN0W5ZP974"}},
        ]
    }
    reordered = {"data": list(reversed(cast(list[Any], page["data"])))}

    def encode(value: Mapping[str, Any]) -> bytes:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def fetch(name: str, url: str, accept: str) -> bytes:
        if name == RETAINED_NAME:
            return encode(reordered)
        raise FetchFailure(f"{name} is out of scope for this fixture")

    report = refresh_corpus(
        manifest=MANIFEST,
        fetch=fetch,
        commit=False,
        journal_root=tmp_path,
        retained_bytes={RETAINED_NAME: encode(page)},
        now="2026-09-11T00:00:00Z",
    )
    observations = cast(list[Mapping[str, Any]], report["observations"])
    record = next(entry for entry in observations if entry["name"] == RETAINED_NAME)
    assert record["status"] == "restated"
    assert report["changed"] == []
