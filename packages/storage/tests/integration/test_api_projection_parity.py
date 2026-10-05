"""CTR-017/CTR-020 parity tests for the public PostgreSQL read records."""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import fields, replace
from datetime import date, datetime
from typing import Any, ClassVar, Iterator, Literal, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg

JsonObject = dict[str, Any]
TemporalView = Literal["world", "belief"]

storage = importlib.import_module("nodetrust_storage")
generated = importlib.import_module("nodetrust_contracts")

ENDING_FACT_ID = uuid5(NAMESPACE_URL, "T271 positive ending fact")
ENDING_PREDICATE = "DIRECTORSHIP_ENDED"
OPEN_QUESTION = "Confirm the next scheduled official register refresh."
DELTA_START = datetime.fromisoformat("2026-07-01T00:00:00+00:00")
DELTA_END = datetime.fromisoformat("2026-08-01T00:00:00+00:00")


class _GeneratedInstance(Protocol):
    def model_dump(self, *, mode: str, by_alias: bool) -> dict[str, object]: ...


class _GeneratedModel(Protocol):
    model_fields: ClassVar[Mapping[str, object]]

    def model_validate(self, value: object, *, from_attributes: bool) -> _GeneratedInstance: ...


class _StorageSurface(Protocol):
    def apply_migrations(self, connection: psycopg.Connection[Any]) -> object: ...

    def commit_claimset(
        self, connection: psycopg.Connection[Any], commit_batch: JsonObject
    ) -> JsonObject: ...

    def retire_fact(
        self, connection: psycopg.Connection[Any], fact_id: UUID, evidence: JsonObject
    ) -> JsonObject: ...

    def get_profile(
        self,
        connection: psycopg.Connection[Any],
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> object: ...

    def get_delta(
        self,
        connection: psycopg.Connection[Any],
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: TemporalView,
    ) -> object: ...


class _DeltaFixture(Protocol):
    FACT_ID: UUID
    OBJECT_ID: UUID
    PREDICATE: str
    SUBJECT_ID: UUID

    def _accepted_batch(
        self,
        *,
        run_id: UUID,
        claim_id: UUID,
        decision_id: UUID,
        evidence_id: UUID,
        document_version_id: UUID,
        document_id: UUID,
        fact_version: int,
        fact_valid_from: date,
        recorded_from: datetime,
        recorded_to: datetime | None,
        status: str,
        change_op: str,
        policy_version: str,
        extractor_version: str,
        text: str,
    ) -> JsonObject: ...

    def _isolated_database(self, surface: object) -> AbstractContextManager[str]: ...


class _ProfileFixture(Protocol):
    PROFILE_RECORDED_AT: datetime
    PROFILE_VALID_AT: date
    SUBJECT_ID: UUID

    def _knowledge_scenario(
        self,
    ) -> AbstractContextManager[tuple[str, object]]: ...

    def _role_connection(
        self, database_url: str, role: str
    ) -> AbstractContextManager[psycopg.Connection[Any]]: ...


delta_fixture = cast(
    _DeltaFixture,
    importlib.import_module("packages.storage.tests.integration.test_delta_history"),
)
profile_fixture = cast(
    _ProfileFixture,
    importlib.import_module("packages.storage.tests.integration.test_m1_read_models"),
)


def _surface() -> _StorageSurface:
    return cast(_StorageSurface, storage)


def _model(name: str) -> _GeneratedModel:
    model = getattr(generated, name, None)
    assert isinstance(model, type), f"generated contract model {name} is missing"
    return cast(_GeneratedModel, model)


def _assert_generated_fields(record: object, model_name: str) -> None:
    actual = {field.name for field in fields(cast(Any, record))}
    expected = set(_model(model_name).model_fields)
    assert expected <= actual, (
        f"public {type(record).__name__} omits generated {model_name} fields: "
        f"{sorted(expected - actual)}"
    )


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _refresh_signed_digests(batch: JsonObject, semantic: JsonObject) -> None:
    semantic_bytes = _canonical(semantic)
    semantic_digest = hashlib.sha256(semantic_bytes).hexdigest()
    signed = cast(JsonObject, batch["signed_claimset"])
    payload = cast(JsonObject, signed["payload"])
    claims = cast(list[JsonObject], payload["claims"])
    claims[0]["semantic_digest"] = semantic_digest
    envelope = cast(JsonObject, signed["envelope"])
    protected = cast(JsonObject, envelope["protected"])
    protected["semantic_digest"] = semantic_digest
    run_state = cast(JsonObject, batch["run_state"])
    projection = cast(JsonObject, run_state["semantic_projection"])
    projection["semantic_digest"] = semantic_digest
    artifacts = cast(list[JsonObject], run_state["artifacts"])
    for artifact in artifacts:
        if artifact["artifact_type"] == "semantic_artifact":
            artifact["digest"] = semantic_digest
            artifact["size_bytes"] = len(semantic_bytes)

    payload_bytes = _canonical(payload)
    payload_digest = hashlib.sha256(payload_bytes).hexdigest()
    protected["payload_digest"] = f"sha256:{payload_digest}"
    protected["payload_size"] = len(payload_bytes)
    for artifact in artifacts:
        if artifact["artifact_type"] == "claimset":
            artifact["digest"] = payload_digest
            artifact["size_bytes"] = len(payload_bytes)


def _accepted_batch(
    label: str,
    *,
    version_no: int,
    valid_from: date,
    recorded_from: datetime,
    change_op: str,
    text: str,
) -> JsonObject:
    batch = delta_fixture._accepted_batch(
        run_id=uuid5(NAMESPACE_URL, f"T271 run {label}"),
        claim_id=uuid5(NAMESPACE_URL, f"T271 claim {label}"),
        decision_id=uuid5(NAMESPACE_URL, f"T271 decision {label}"),
        evidence_id=uuid5(NAMESPACE_URL, f"T271 evidence {label}"),
        document_version_id=uuid5(NAMESPACE_URL, f"T271 document version {label}"),
        document_id=uuid5(NAMESPACE_URL, f"T271 document {label}"),
        fact_version=version_no,
        fact_valid_from=valid_from,
        recorded_from=recorded_from,
        recorded_to=None,
        status="accepted",
        change_op=change_op,
        policy_version=f"policy-{version_no}",
        extractor_version=f"extractor-{version_no}",
        text=text,
    )
    source = cast(list[JsonObject], batch["source_records"])[0]
    source["predicate_authority"] = [
        {"predicate": delta_fixture.PREDICATE, "authority": "authoritative"},
        {"predicate": ENDING_PREDICATE, "authority": "authoritative"},
    ]
    run_state = cast(JsonObject, batch["run_state"])
    coverage = cast(JsonObject, run_state["coverage"])
    coverage["open_questions"] = [OPEN_QUESTION]
    coverage["unresolved"] = 1
    return batch


def _ending_evidence_batch() -> tuple[JsonObject, UUID]:
    valid_from = date(2026, 7, 25)
    batch = _accepted_batch(
        "positive-ending-evidence",
        version_no=1,
        valid_from=valid_from,
        recorded_from=datetime.fromisoformat("2026-07-24T09:00:00+00:00"),
        change_op="create",
        text="The official notice states Alice's directorship ended on 25 July 2026.",
    )
    signed = cast(JsonObject, batch["signed_claimset"])
    payload = cast(JsonObject, signed["payload"])
    claim = cast(list[JsonObject], payload["claims"])[0]
    claim["predicate"] = ENDING_PREDICATE
    fact = cast(list[JsonObject], batch["fact_projections"])[0]
    fact["fact_id"] = str(ENDING_FACT_ID)
    fact["predicate"] = ENDING_PREDICATE
    decision = cast(list[JsonObject], batch["decision_events"])[0]
    decision["accepted_fact_refs"] = [str(ENDING_FACT_ID)]
    semantic = {
        "object_id": str(delta_fixture.OBJECT_ID),
        "predicate": ENDING_PREDICATE,
        "subject_id": str(delta_fixture.SUBJECT_ID),
        "valid_from": valid_from.isoformat(),
    }
    _refresh_signed_digests(batch, semantic)
    evidence_id = UUID(cast(list[str], fact["evidence_ids"])[0])
    return batch, evidence_id


@contextmanager
def _delta_scenario() -> Iterator[str]:
    surface = _surface()
    initial = _accepted_batch(
        "created",
        version_no=1,
        valid_from=date(2026, 7, 1),
        recorded_from=datetime.fromisoformat("2026-07-05T09:00:00+00:00"),
        change_op="create",
        text="The official filing says Alice became a director on 1 July 2026.",
    )
    correction = _accepted_batch(
        "superseded",
        version_no=2,
        valid_from=date(2026, 6, 15),
        recorded_from=datetime.fromisoformat("2026-07-20T14:30:00+00:00"),
        change_op="supersede",
        text="A corrected filing says Alice became a director on 15 June 2026.",
    )
    ending, ending_evidence_id = _ending_evidence_batch()
    with delta_fixture._isolated_database(cast(Any, surface)) as database_url:
        with psycopg.connect(database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            for batch in (initial, correction, ending):
                surface.commit_claimset(connection, batch)
                connection.commit()
            surface.retire_fact(
                connection,
                delta_fixture.FACT_ID,
                {
                    "kind": "official_end_notice",
                    "evidence_id": str(ending_evidence_id),
                    "observed_at": "2026-07-25T09:00:00Z",
                },
            )
            connection.commit()
        yield database_url


def _read_delta(database_url: str, entity_id: UUID) -> object:
    with profile_fixture._role_connection(database_url, "nodetrust_api") as connection:
        return _surface().get_delta(
            connection,
            entity_id,
            start=DELTA_START,
            end=DELTA_END,
            temporal_view="belief",
        )


def _target_changes(delta: object) -> tuple[object, ...]:
    changes = cast(Sequence[object], getattr(delta, "changes"))
    target: list[object] = []
    for change in changes:
        before = getattr(change, "fact_before")
        after = getattr(change, "fact_after")
        identifiers = {
            getattr(reference, "fact_id") for reference in (before, after) if reference is not None
        }
        if delta_fixture.FACT_ID in identifiers:
            target.append(change)
    return tuple(target)


def test_profile_public_record_exposes_every_generated_contract_field() -> None:
    with profile_fixture._knowledge_scenario() as (database_url, _scenario):
        with profile_fixture._role_connection(database_url, "nodetrust_api") as connection:
            profile = _surface().get_profile(
                connection,
                profile_fixture.SUBJECT_ID,
                valid_at=profile_fixture.PROFILE_VALID_AT,
                recorded_at=profile_fixture.PROFILE_RECORDED_AT,
            )

    accepted = cast(Sequence[object], getattr(profile, "accepted_facts"))[0]
    fact = getattr(accepted, "fact")
    unknown = cast(Sequence[object], getattr(profile, "unknowns"))[0]
    coverage = getattr(profile, "coverage")
    for record, model_name in (
        (profile, "QueryProfile"),
        (accepted, "QueryProfileAcceptedFact"),
        (fact, "Fact"),
        (unknown, "QueryProfileExplicitUnknown"),
        (coverage, "QueryProfileCoverage"),
    ):
        _assert_generated_fields(record, model_name)

    contract = _model("QueryProfile").model_validate(profile, from_attributes=True)
    payload = contract.model_dump(mode="json", by_alias=True)
    assert payload["document_type"] == "PROFILE_RESULT"
    assert payload["schema_version"] == "1.0.0"
    assert cast(list[object], payload["unknowns"])
    assert cast(JsonObject, payload["coverage"])["unresolved"]


def test_delta_public_record_exposes_context_and_stable_storage_identity() -> None:
    with _delta_scenario() as database_url:
        first = _read_delta(database_url, delta_fixture.SUBJECT_ID)
        replay = _read_delta(database_url, delta_fixture.SUBJECT_ID)

    _assert_generated_fields(first, "QueryDeltaResult")
    first_changes = _target_changes(first)
    replay_changes = _target_changes(replay)
    assert len(first_changes) == len(replay_changes) == 3
    for change in first_changes:
        _assert_generated_fields(change, "QueryDeltaChangeBase")
        assert isinstance(getattr(change, "effective_at"), date)
        assert not isinstance(getattr(change, "effective_at"), datetime)
    first_ids = tuple(getattr(change, "change_id") for change in first_changes)
    replay_ids = tuple(getattr(change, "change_id") for change in replay_changes)
    assert all(isinstance(change_id, str) and change_id for change_id in first_ids)
    assert first_ids == replay_ids


def test_delta_variants_and_interpretation_only_support_are_contract_valid() -> None:
    with _delta_scenario() as database_url:
        delta = _read_delta(database_url, delta_fixture.SUBJECT_ID)

    changes = _target_changes(delta)
    by_type = {getattr(change, "change_type"): change for change in changes}
    assert set(by_type) == {"created", "retired", "superseded"}
    assert getattr(by_type["created"], "fact_before") is None
    assert getattr(by_type["created"], "fact_after") is not None
    assert getattr(by_type["retired"], "fact_before") is not None
    assert getattr(by_type["retired"], "fact_after") is None

    superseded = by_type["superseded"]
    interpretation_only = replace(
        cast(Any, superseded),
        cause="re_evaluation",
        evidence_added=(),
    )
    assert getattr(interpretation_only, "citations"), (
        "an interpretation-only transition must retain its support citations"
    )
    _model("QueryDeltaChangeBase").model_validate(interpretation_only, from_attributes=True)


def test_no_supported_delta_is_an_explicit_generated_result_with_coverage() -> None:
    missing_entity = uuid5(NAMESPACE_URL, "T271 entity with no supported change")
    with _delta_scenario() as database_url:
        delta = _read_delta(database_url, missing_entity)

    assert getattr(delta, "outcome") == "no_supported_change"
    assert tuple(cast(Sequence[object], getattr(delta, "changes"))) == ()
    _assert_generated_fields(delta, "QueryDeltaResult")
    coverage = getattr(delta, "coverage")
    _assert_generated_fields(coverage, "QueryDeltaCoverage")
    unresolved = cast(Sequence[object], getattr(coverage, "unresolved"))
    for item in unresolved:
        _assert_generated_fields(item, "QueryDeltaUnresolvedCoverage")
    contract = _model("QueryDeltaResult").model_validate(delta, from_attributes=True)
    payload = contract.model_dump(mode="json", by_alias=True)
    assert payload["changes"] == []
    assert cast(JsonObject, payload["coverage"])
