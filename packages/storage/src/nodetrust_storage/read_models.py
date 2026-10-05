"""Immutable PostgreSQL read models for accepted M1 knowledge."""

from __future__ import annotations

import hashlib
import importlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import InitVar, dataclass, fields, is_dataclass
from datetime import date, datetime
from types import MappingProxyType
from typing import Any, Literal, cast
from uuid import UUID, uuid5

from psycopg import Connection

from .citation_chain import CitationChainNotCompletedError

DbConnection = Connection[Any]
TemporalView = Literal["world", "belief"]
DeltaCause = Literal["new_evidence", "re_evaluation", "policy_change", "correction"]
DeltaChangeType = Literal["created", "retired", "superseded"]

_CITATION_NAMESPACE = UUID("f3b58dba-ef69-5d70-89f8-c56d24ad374a")


class _Identifier(str):
    """Contract string identifier that remains comparable with legacy UUID readers."""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, UUID):
            return str(self) == str(other)
        return super().__eq__(other)

    def __hash__(self) -> int:
        return hash(UUID(self))


@dataclass(frozen=True, slots=True)
class RunStatusRecord:
    """A run state safe for API or RLS-scoped Planner presentation."""

    run_id: UUID
    state: str
    started_at: datetime
    completed_at: datetime | None
    checkpoint_id: UUID | None
    verification_state: str | None


@dataclass(frozen=True, slots=True)
class FactReadRecord:
    """One evidence-backed retained fact version."""

    fact_id: UUID
    version_no: int
    subject_id: UUID
    predicate: str
    object_id: UUID
    qualifiers: Mapping[str, object]
    valid_from: date | None
    valid_to: date | None
    date_unknown_reason: str | None
    recorded_from: datetime
    recorded_to: datetime | None
    status: str
    change_op: str
    evidence_ids: tuple[UUID, ...]
    independence_groups: tuple[str, ...]
    confidence: float | None
    last_verified_at: datetime | None
    retirement_evidence_id: UUID | None
    policy_version: str
    extractor_version: str
    taxonomy_version: str
    run_id: UUID | None


@dataclass(frozen=True, slots=True)
class ProfileFactRecord:
    """An accepted profile fact and its exact citation-chain references."""

    fact: FactReadRecord
    citation_chain_refs: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class UnknownRecord:
    """An explicit unknown value with the retained reason it is unknown."""

    field: str
    value: None
    reason: str


@dataclass(frozen=True, slots=True)
class CoverageRecord:
    """Open-world source coverage and unresolved work."""

    sources_checked: tuple[UUID, ...]
    sources_overdue: tuple[UUID, ...]
    unresolved: tuple[str, ...]


@dataclass(frozen=True)
class ProfileRecord:
    """Accepted knowledge for one entity at independent world and belief times."""

    document_type: Literal["PROFILE_RESULT"]
    schema_version: Literal["1.0.0"]
    entity_ref: UUID
    as_of: datetime
    accepted_facts: tuple[ProfileFactRecord, ...]
    unknowns: tuple[UnknownRecord, ...]
    coverage: CoverageRecord
    exposure: None
    _valid_at_input: InitVar[date]

    def __post_init__(self, _valid_at_input: date) -> None:
        object.__setattr__(self, "_valid_at", _valid_at_input)

    @property
    def valid_at(self) -> date:
        """Compatibility view of the independent world-date selector."""

        return cast(date, self.__dict__["_valid_at"])

    @property
    def recorded_at(self) -> datetime:
        """Compatibility alias for the contract's belief-time as_of instant."""

        return self.as_of


@dataclass(frozen=True, slots=True)
class CitationFactRecord:
    fact_id: UUID
    version_no: int
    decision_id: UUID
    run_id: UUID
    valid_from: date | None
    valid_to: date | None
    date_unknown_reason: str | None
    recorded_from: datetime
    recorded_to: datetime | None
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class CitationDecisionRecord:
    decision_id: UUID
    fact_id: UUID
    fact_version_no: int
    claim_id: UUID
    run_id: UUID
    decided_at: datetime
    disposition: str


@dataclass(frozen=True, slots=True)
class CitationClaimRecord:
    claim_id: UUID
    run_id: UUID
    semantic_digest: str
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class CitationEvidenceRecord:
    evidence_id: UUID
    document_version_id: UUID
    start_offset: int
    end_offset: int
    offset_coordinate_system: Literal["unicode_code_point"]
    offset_interval: Literal["half_open"]
    quoted_text: str
    content_trust: Literal["untrusted_source_text"]
    verdict: str


@dataclass(frozen=True, slots=True)
class CitationDocumentRecord:
    document_version_id: UUID
    source_id: UUID
    content_digest: str
    blob_ref: str
    published_at: datetime | None
    published_at_unknown_reason: str | None
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class CitationContentRecord:
    """Retained-content descriptor for one accepted fact evidence path."""

    evidence_id: UUID
    document_version_id: UUID
    blob_ref: str
    content_digest: str
    media_type: str
    charset: str | None


@dataclass(frozen=True, slots=True)
class CitationSourceRecord:
    source_id: UUID
    source_key: str
    source_version: int
    name: str
    producer_use: str


@dataclass(frozen=True, slots=True)
class CitationRunRecord:
    run_id: UUID
    config_hash: str
    run_envelope_digest: str
    world_clock_as_of: datetime
    state: str


@dataclass(frozen=True, slots=True)
class CitationAssertionRecord:
    assertion_id: UUID
    text: str
    rendering: str
    fact_id: UUID
    fact_version_no: int


@dataclass(frozen=True, slots=True)
class CitationChainRecord:
    """The complete acceptance path from fact to retained source."""

    schema_version: Literal["1.0.0"]
    citation_chain_id: UUID
    chain_digest: str
    as_of: datetime
    belief_as_of: datetime
    assertion: CitationAssertionRecord
    fact: CitationFactRecord
    decision: CitationDecisionRecord
    claim: CitationClaimRecord
    evidence_spans: tuple[CitationEvidenceRecord, ...]
    document_versions: tuple[CitationDocumentRecord, ...]
    sources: tuple[CitationSourceRecord, ...]
    run: CitationRunRecord


@dataclass(frozen=True, slots=True)
class CompletedFactCitationRecord:
    """One time-scoped accepted fact with its completed provenance closure."""

    fact: FactReadRecord
    citation_chain: CitationChainRecord


@dataclass(frozen=True, slots=True)
class CompletedRunEnvelopeRecord:
    """One exact completed RunEnvelope plus its mechanically derived content address."""

    schema_version: object
    run_id: object
    attempt_number: object
    predecessor_run_id: object
    config_hash: object
    code_commit: object
    execution: object
    state: object
    semantic_projection: object
    source_snapshot: object
    recording_sets: object
    coverage: object
    budget: object
    artifacts: object
    telemetry: object
    started_at: object
    finished_at: object
    recorded_from: object
    recorded_to: object
    run_envelope_digest: str


@dataclass(frozen=True, slots=True)
class FactReferenceRecord:
    fact_id: str
    version_no: int


@dataclass(frozen=True, slots=True)
class DeltaCitationRecord:
    fact_id: str
    evidence_id: str


@dataclass(frozen=True, slots=True)
class DeltaScopeRecord:
    entity_refs: tuple[str, ...]
    predicate_ids: tuple[str, ...]
    jurisdictions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DeltaUnknownRecord:
    path: str
    reason: str


@dataclass(frozen=True, slots=True, eq=False)
class DeltaUnresolvedCoverageRecord:
    subject_ref: str
    reason: str

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.reason == other
        if isinstance(other, DeltaUnresolvedCoverageRecord):
            return (self.subject_ref, self.reason) == (other.subject_ref, other.reason)
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.subject_ref, self.reason))


@dataclass(frozen=True, slots=True)
class DeltaCoverageRecord:
    checked_source_ids: tuple[str, ...]
    overdue_source_ids: tuple[str, ...]
    unresolved: tuple[DeltaUnresolvedCoverageRecord, ...]

    @property
    def sources_checked(self) -> tuple[UUID, ...]:
        """Compatibility alias for the original storage read record."""

        return tuple(UUID(value) for value in self.checked_source_ids)

    @property
    def sources_overdue(self) -> tuple[UUID, ...]:
        """Compatibility alias for the original storage read record."""

        return tuple(UUID(value) for value in self.overdue_source_ids)


@dataclass(frozen=True, slots=True)
class DeltaChangeRecord:
    change_id: str
    change_type: DeltaChangeType
    fact_before: FactReferenceRecord | None
    fact_after: FactReferenceRecord | None
    cause: DeltaCause
    evidence_added: tuple[str, ...]
    citations: tuple[DeltaCitationRecord, ...]
    detected_at: datetime
    effective_at: date | None
    effective_at_unknown_reason: str | None
    policy_version: str
    extractor_version: str


@dataclass(frozen=True, slots=True)
class DeltaRecord:
    """Evidence-backed changes over one explicit half-open time interval."""

    kind: Literal["delta_result"]
    from_: datetime
    to: datetime
    temporal_view: TemporalView
    scope: DeltaScopeRecord
    outcome: Literal["changes", "no_supported_change"]
    changes: tuple[DeltaChangeRecord, ...]
    unknowns: tuple[DeltaUnknownRecord, ...]
    coverage: DeltaCoverageRecord

    @property
    def interval_from(self) -> datetime:
        """Compatibility alias for the generated contract's from field."""

        return self.from_

    @property
    def interval_to(self) -> datetime:
        """Compatibility alias for the generated contract's to field."""

        return self.to


@dataclass(frozen=True, slots=True)
class _StoredFact:
    public: FactReadRecord
    date_unknown_reason: str | None
    claim_id: UUID
    decision_id: UUID
    run_id: UUID
    change_op: str
    explicit_cause: str | None
    policy_version: str
    extractor_version: str
    taxonomy_version: str
    change_id: UUID


_FACT_COLUMNS = """
    fact_id, version_no, subject_id, predicate, object_id, qualifiers,
    valid_from, valid_to, date_unknown_reason, recorded_from, recorded_to,
    status, confidence, evidence_ids, claim_id, decision_id, run_id,
    change_op, explicit_cause, policy_version, extractor_version, taxonomy_version,
    change_id, independence_groups, last_verified_at, retirement_evidence_id
"""


def _freeze_value(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze_value(child) for key, child in value.items()})
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return tuple(_freeze_value(child) for child in value)
    return value


def _immutable_mapping(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise RuntimeError(f"{label} must be a JSON object")
    frozen = _freeze_value(value)
    return cast(Mapping[str, object], frozen)


def _uuid_tuple(value: object, *, label: str) -> tuple[UUID, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise RuntimeError(f"{label} must be an ordered UUID collection")
    return tuple(item if isinstance(item, UUID) else UUID(str(item)) for item in value)


def _string_tuple(value: object, *, label: str) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise RuntimeError(f"{label} must be an ordered string collection")
    if any(not isinstance(item, str) or not item for item in value):
        raise RuntimeError(f"{label} contains an invalid string")
    return tuple(cast(str, item) for item in value)


def _identifier(value: UUID) -> str:
    return _Identifier(str(value))


def _stored_fact(row: tuple[Any, ...]) -> _StoredFact:
    confidence = row[12]
    change_op = row[17]
    if not isinstance(change_op, str) or change_op not in {
        "create",
        "retire",
        "supersede",
    }:
        raise RuntimeError("retained fact has no recognized change operation")
    public = FactReadRecord(
        fact_id=cast(UUID, row[0]),
        version_no=cast(int, row[1]),
        subject_id=cast(UUID, row[2]),
        predicate=cast(str, row[3]),
        object_id=cast(UUID, row[4]),
        qualifiers=_immutable_mapping(row[5], label="fact qualifiers"),
        valid_from=cast(date | None, row[6]),
        valid_to=cast(date | None, row[7]),
        date_unknown_reason=cast(str | None, row[8]),
        recorded_from=cast(datetime, row[9]),
        recorded_to=cast(datetime | None, row[10]),
        status=cast(str, row[11]),
        change_op=change_op,
        evidence_ids=_uuid_tuple(row[13], label="fact evidence"),
        independence_groups=_string_tuple(row[23], label="fact independence groups"),
        confidence=None if confidence is None else float(confidence),
        last_verified_at=cast(datetime | None, row[24]),
        retirement_evidence_id=cast(UUID | None, row[25]),
        policy_version=cast(str, row[19]),
        extractor_version=cast(str, row[20]),
        taxonomy_version=cast(str, row[21]),
        run_id=cast(UUID | None, row[16]),
    )
    if not public.evidence_ids:
        raise RuntimeError("retained fact has no evidence")
    return _StoredFact(
        public=public,
        date_unknown_reason=cast(str | None, row[8]),
        claim_id=cast(UUID, row[14]),
        decision_id=cast(UUID, row[15]),
        run_id=cast(UUID, row[16]),
        change_op=change_op,
        explicit_cause=cast(str | None, row[18]),
        policy_version=cast(str, row[19]),
        extractor_version=cast(str, row[20]),
        taxonomy_version=cast(str, row[21]),
        change_id=cast(UUID, row[22]),
    )


def _require_aware(value: datetime, *, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must include a UTC offset")


def _citation_chain_id(fact_id: UUID, version_no: int) -> UUID:
    return uuid5(_CITATION_NAMESPACE, f"{fact_id}:{version_no}")


def _canonical_bytes(value: object) -> bytes:
    module = importlib.import_module("nodetrust_orchestration")
    operation = getattr(module, "canonicalize_rfc8785", None)
    if not callable(operation):
        raise RuntimeError("public RFC 8785 canonicalizer is unavailable")
    return cast(Callable[[object], bytes], operation)(value)


def _json_value(value: object) -> object:
    if isinstance(value, datetime):
        rendered = value.isoformat()
        return rendered.removesuffix("+00:00") + "Z" if rendered.endswith("+00:00") else rendered
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _json_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _json_value(child) for key, child in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_json_value(child) for child in value]
    return value


def _content_digest(value: object, *, prefixed: bool) -> str:
    digest = hashlib.sha256(_canonical_bytes(value)).hexdigest()
    return f"sha256:{digest}" if prefixed else digest


def _completed_envelope_record(value: object) -> CompletedRunEnvelopeRecord:
    if not isinstance(value, Mapping):
        raise RuntimeError("completed RunEnvelope projection is not an object")
    required = (
        "schema_version",
        "run_id",
        "attempt_number",
        "predecessor_run_id",
        "config_hash",
        "code_commit",
        "execution",
        "state",
        "semantic_projection",
        "source_snapshot",
        "recording_sets",
        "coverage",
        "budget",
        "artifacts",
        "telemetry",
        "started_at",
        "finished_at",
        "recorded_from",
        "recorded_to",
    )
    if set(value) != set(required):
        raise RuntimeError("completed RunEnvelope projection is not closed")
    immutable = {key: _freeze_value(value[key]) for key in required}
    return CompletedRunEnvelopeRecord(
        **immutable,
        run_envelope_digest=_content_digest(dict(value), prefixed=True),
    )


def _coverage(connection: DbConnection, entity_id: UUID) -> CoverageRecord:
    checked = {
        cast(UUID, row[0])
        for row in connection.execute(
            """
            SELECT source_id
            FROM public.api_entity_source_coverage
            WHERE entity_id = %s
            ORDER BY source_id
            """,
            (entity_id,),
        ).fetchall()
    }
    eligible = {
        cast(UUID, row[0])
        for row in connection.execute(
            "SELECT source_id FROM public.api_eligible_sources ORDER BY source_id"
        ).fetchall()
    }
    unresolved: set[str] = set()
    for row in connection.execute(
        """
        SELECT open_questions
        FROM public.api_entity_run_coverage
        WHERE entity_id = %s
        ORDER BY run_id
        """,
        (entity_id,),
    ).fetchall():
        questions = row[0]
        if isinstance(questions, Sequence) and not isinstance(questions, (str, bytes, bytearray)):
            unresolved.update(
                question for question in questions if isinstance(question, str) and question
            )
    return CoverageRecord(
        sources_checked=tuple(sorted(checked, key=str)),
        sources_overdue=tuple(sorted(eligible - checked, key=str)),
        unresolved=tuple(sorted(unresolved)),
    )


def get_run_status(
    connection: DbConnection,
    run_id: UUID,
) -> RunStatusRecord | None:
    """Read one run through either the API view or the Planner's RLS view."""

    identity = connection.execute("SELECT current_user, session_user").fetchone()
    if identity is None:
        raise RuntimeError("database identity is unavailable")
    current_user, session_user = (str(identity[0]), str(identity[1]))
    if "nodetrust_planner" in {current_user, session_user}:
        statement = """
            SELECT run_id, status, started_at, completed_at, run_state,
                   checkpoint_id, verification_state
            FROM public.planner_run_status
            WHERE run_id = %s
        """
    elif "nodetrust_api" in {current_user, session_user}:
        statement = """
            SELECT run_id, status, started_at, completed_at, run_state,
                   checkpoint_id, verification_state
            FROM public.api_run_status
            WHERE run_id = %s
        """
    else:
        raise PermissionError("run status requires the API or Planner database role")

    row = connection.execute(statement, (run_id,)).fetchone()
    if row is None:
        return None
    started_at = row[2]
    if not isinstance(started_at, datetime):
        raise RuntimeError("retained run has no start timestamp")
    state = row[4] if isinstance(row[4], str) else row[1]
    return RunStatusRecord(
        run_id=cast(UUID, row[0]),
        state=cast(str, state),
        started_at=started_at,
        completed_at=cast(datetime | None, row[3]),
        checkpoint_id=cast(UUID | None, row[5]),
        verification_state=cast(str | None, row[6]),
    )


def list_due_runs(
    connection: DbConnection,
    *,
    limit: int,
) -> tuple[RunStatusRecord, ...]:
    """List the most recently completed runs through the API or Planner's RLS view.

    "Due for diagnosis" here means only "completed" — the maintainer brain (`PRO-003`) has no
    persisted memory of which runs it already diagnosed, so re-diagnosing an already-diagnosed
    run is expected and harmless: `create_proposal`'s deterministic `proposal_id` already makes a
    repeat diagnosis of the same failure idempotent.
    """

    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")

    identity = connection.execute("SELECT current_user, session_user").fetchone()
    if identity is None:
        raise RuntimeError("database identity is unavailable")
    current_user, session_user = (str(identity[0]), str(identity[1]))
    if "nodetrust_planner" in {current_user, session_user}:
        statement = """
            SELECT run_id, status, started_at, completed_at, run_state,
                   checkpoint_id, verification_state
            FROM public.planner_run_status
            WHERE status = 'completed'
            ORDER BY completed_at DESC, run_id
            LIMIT %s
        """
    elif "nodetrust_api" in {current_user, session_user}:
        statement = """
            SELECT run_id, status, started_at, completed_at, run_state,
                   checkpoint_id, verification_state
            FROM public.api_run_status
            WHERE status = 'completed'
            ORDER BY completed_at DESC, run_id
            LIMIT %s
        """
    else:
        raise PermissionError("due-run listing requires the API or Planner database role")

    rows = connection.execute(statement, (limit,)).fetchall()
    records: list[RunStatusRecord] = []
    for row in rows:
        started_at = row[2]
        if not isinstance(started_at, datetime):
            raise RuntimeError("retained run has no start timestamp")
        state = row[4] if isinstance(row[4], str) else row[1]
        records.append(
            RunStatusRecord(
                run_id=cast(UUID, row[0]),
                state=cast(str, state),
                started_at=started_at,
                completed_at=cast(datetime | None, row[3]),
                checkpoint_id=cast(UUID | None, row[5]),
                verification_state=cast(str | None, row[6]),
            )
        )
    return tuple(records)


def get_fact_run_status(
    connection: DbConnection,
    fact_id: UUID,
    *,
    version_no: int,
) -> RunStatusRecord | None:
    """Read the run state for one exact accepted fact version."""

    if isinstance(version_no, bool) or not isinstance(version_no, int) or version_no < 1:
        raise ValueError("version_no must be at least one")
    row = connection.execute(
        """
        SELECT run_status.run_id,
               run_status.run_state AS state,
               run_status.started_at,
               run_status.completed_at,
               run_status.checkpoint_id,
               run_status.verification_state
        FROM public.api_fact_versions AS fact_version
        JOIN public.api_run_status AS run_status
          ON run_status.run_id = fact_version.run_id
        WHERE fact_version.fact_id = %s
          AND fact_version.version_no = %s
          AND fact_version.status = 'accepted'
        """,
        (fact_id, version_no),
    ).fetchone()
    if row is None:
        return None
    if not isinstance(row, Sequence) or isinstance(row, (str, bytes, bytearray)):
        raise RuntimeError("accepted fact run status has an invalid result row")
    if len(row) != 6:
        raise RuntimeError("accepted fact run status must contain exactly six fields")

    run_id, state, started_at, completed_at, checkpoint_id, verification_state = row
    if not isinstance(run_id, UUID):
        raise RuntimeError("accepted fact run status has an invalid run identifier")
    if not isinstance(state, str) or not state:
        raise RuntimeError("accepted fact run status has an invalid state")
    if not isinstance(started_at, datetime):
        raise RuntimeError("accepted fact run status has an invalid start timestamp")
    if started_at.tzinfo is None or started_at.utcoffset() is None:
        raise RuntimeError("accepted fact run status start timestamp must include a UTC offset")
    if completed_at is not None:
        if not isinstance(completed_at, datetime):
            raise RuntimeError("accepted fact run status has an invalid completion timestamp")
        if completed_at.tzinfo is None or completed_at.utcoffset() is None:
            raise RuntimeError(
                "accepted fact run status completion timestamp must include a UTC offset"
            )
    if checkpoint_id is not None and not isinstance(checkpoint_id, UUID):
        raise RuntimeError("accepted fact run status has an invalid checkpoint identifier")
    if verification_state is not None and (
        not isinstance(verification_state, str) or not verification_state
    ):
        raise RuntimeError("accepted fact run status has an invalid verification state")
    return RunStatusRecord(
        run_id=run_id,
        state=state,
        started_at=started_at,
        completed_at=completed_at,
        checkpoint_id=checkpoint_id,
        verification_state=verification_state,
    )


def get_completed_run_envelope(
    connection: DbConnection,
    run_id: UUID,
) -> CompletedRunEnvelopeRecord | None:
    """Return an exact envelope only after its immutable recovery proof is accepted."""

    row = connection.execute(
        """
        SELECT envelope
        FROM public.api_completed_run_envelopes
        WHERE run_id = %s
        """,
        (run_id,),
    ).fetchone()
    if row is None:
        return None
    return _completed_envelope_record(row[0])


def get_m1_artifact_assembly_bundle(
    connection: DbConnection,
    run_id: UUID,
) -> dict[str, object] | None:
    """Read one closed completed-run scorer-input bundle with its derived digest."""

    row = connection.execute(
        """
        SELECT artifact_input
        FROM public.api_m1_artifact_assembly_bundles
        WHERE run_id = %s
        """,
        (run_id,),
    ).fetchone()
    if row is None:
        return None
    payload = row[0]
    if not isinstance(payload, dict):
        raise RuntimeError("M1 artifact assembly bundle has an invalid payload")
    bundle = cast(dict[str, object], _json_value(payload))
    observed = bundle.get("observed_status")
    envelope = bundle.get("run_envelope")
    if not isinstance(observed, dict) or not isinstance(envelope, dict):
        raise RuntimeError("M1 artifact assembly bundle has an invalid identity closure")
    if "run_envelope_digest" in observed:
        raise RuntimeError("M1 artifact assembly bundle stored a caller-derived digest")
    try:
        digest = hashlib.sha256(_canonical_bytes(envelope)).hexdigest()
    except (RuntimeError, TypeError, ValueError):
        raise RuntimeError("M1 artifact assembly bundle has an invalid run envelope") from None
    observed["run_envelope_digest"] = digest
    return bundle


def get_citation_content(
    connection: DbConnection,
    fact_id: UUID,
    *,
    version_no: int,
    evidence_id: UUID,
) -> CitationContentRecord | None:
    """Read retained-content metadata for one exact completed citation path."""

    if isinstance(version_no, bool) or not isinstance(version_no, int) or version_no < 1:
        raise ValueError("version_no must be at least one")
    row = connection.execute(
        """
        SELECT evidence_id, document_version_id, blob_ref, content_digest,
               media_type, charset
        FROM public.api_citation_paths
        WHERE fact_id = %s
          AND version_no = %s
          AND evidence_id = %s
          AND evidence_id = ANY(fact_evidence_ids)
        """,
        (fact_id, version_no, evidence_id),
    ).fetchone()
    if row is None:
        return None
    if not isinstance(row, Sequence) or isinstance(row, (str, bytes, bytearray)):
        raise RuntimeError("citation content has an invalid result row")
    if len(row) != 6:
        raise RuntimeError("citation content must contain exactly six fields")

    retained_evidence_id, document_version_id, blob_ref, content_digest, media_type, charset = row
    if not isinstance(retained_evidence_id, UUID) or retained_evidence_id != evidence_id:
        raise RuntimeError("citation content has an invalid evidence identifier")
    if not isinstance(document_version_id, UUID):
        raise RuntimeError("citation content has an invalid document version identifier")
    if not isinstance(content_digest, str) or not content_digest.startswith("sha256:"):
        raise RuntimeError("citation content has an invalid content digest")
    digest = content_digest.removeprefix("sha256:")
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise RuntimeError("citation content has an invalid content digest")
    if blob_ref != f"blob:sha256:{digest}":
        raise RuntimeError("citation content has an invalid blob reference")
    if (
        not isinstance(media_type, str)
        or len(media_type) > 255
        or media_type.count("/") != 1
        or any(character.isspace() for character in media_type)
        or any(not component for component in media_type.split("/"))
    ):
        raise RuntimeError("citation content has an invalid media type")
    if charset is not None and (
        not isinstance(charset, str) or not charset.strip() or len(charset) > 128
    ):
        raise RuntimeError("citation content has an invalid charset")
    return CitationContentRecord(
        evidence_id=retained_evidence_id,
        document_version_id=document_version_id,
        blob_ref=blob_ref,
        content_digest=content_digest,
        media_type=media_type,
        charset=charset,
    )


def get_profile(
    connection: DbConnection,
    entity_id: UUID,
    *,
    valid_at: date,
    recorded_at: datetime,
) -> ProfileRecord:
    """Return accepted facts plus explicit unknowns and open-world coverage."""

    _require_aware(recorded_at, name="recorded_at")
    rows = connection.execute(
        f"""
        SELECT {_FACT_COLUMNS}
        FROM public.api_fact_versions
        WHERE subject_id = %s
          AND status = 'accepted'
          AND (valid_from IS NULL OR valid_from <= %s)
          AND (valid_to IS NULL OR %s < valid_to)
          AND recorded_from <= %s
          AND (recorded_to IS NULL OR %s < recorded_to)
        ORDER BY predicate, fact_id, version_no
        """,
        (entity_id, valid_at, valid_at, recorded_at, recorded_at),
    ).fetchall()
    facts = tuple(_stored_fact(row) for row in rows)
    profile_facts = tuple(
        ProfileFactRecord(
            fact=fact.public,
            citation_chain_refs=(
                (_citation_chain_id(fact.public.fact_id, fact.public.version_no),)
                if fact.public.evidence_ids
                else ()
            ),
        )
        for fact in facts
    )
    unknown_keys: set[tuple[str, str]] = set()
    for fact in facts:
        if fact.public.valid_from is None and fact.date_unknown_reason:
            unknown_keys.add(("valid_from", fact.date_unknown_reason))
        for key, reason in fact.public.qualifiers.items():
            if not key.endswith("_unknown_reason") or not isinstance(reason, str) or not reason:
                continue
            field = key.removesuffix("_unknown_reason")
            if fact.public.qualifiers.get(field) is None:
                unknown_keys.add((field, reason))
    if not profile_facts and not unknown_keys:
        unknown_keys.add(
            (
                "accepted_facts",
                "No accepted fact is retained for this entity at the requested as-of.",
            )
        )
    return ProfileRecord(
        document_type="PROFILE_RESULT",
        schema_version="1.0.0",
        entity_ref=entity_id,
        as_of=recorded_at,
        accepted_facts=profile_facts,
        unknowns=tuple(
            UnknownRecord(field=field, value=None, reason=reason)
            for field, reason in sorted(unknown_keys)
        ),
        coverage=_coverage(connection, entity_id),
        exposure=None,
        _valid_at_input=valid_at,
    )


def list_completed_fact_citations(
    connection: DbConnection,
    *,
    as_of: datetime,
    temporal_view: TemporalView,
) -> tuple[CompletedFactCitationRecord, ...]:
    """Return only facts whose completed citation closures are visible at ``as_of``.

    This is the narrow public substrate for PATH, SCREEN, and ASK.  It reads only
    security-barrier API projections; an accepted fact without a completed run is not
    an answerable fact.
    """

    _require_aware(as_of, name="as_of")
    if temporal_view not in {"world", "belief"}:
        raise ValueError("temporal_view must be world or belief")
    valid_at = as_of.date()
    rows = connection.execute(
        f"""
        SELECT {_FACT_COLUMNS}
        FROM public.api_fact_versions AS fact
        WHERE fact.status = 'accepted'
          AND (fact.valid_from IS NULL OR fact.valid_from <= %s)
          AND (fact.valid_to IS NULL OR %s < fact.valid_to)
          AND fact.recorded_from <= %s
          AND (fact.recorded_to IS NULL OR %s < fact.recorded_to)
          AND EXISTS (
              SELECT 1
              FROM public.api_citation_paths AS citation
              WHERE citation.fact_id = fact.fact_id
                AND citation.version_no = fact.version_no
          )
        ORDER BY fact.fact_id, fact.version_no
        """,
        (valid_at, valid_at, as_of, as_of),
    ).fetchall()
    del temporal_view  # Both clocks bound visibility; callers retain the requested view label.
    result: list[CompletedFactCitationRecord] = []
    for row in rows:
        stored = _stored_fact(cast(tuple[Any, ...], row))
        chain = get_citation_chain(
            connection,
            stored.public.fact_id,
            version_no=stored.public.version_no,
        )
        if chain is None:
            raise RuntimeError("completed citation projection changed during an accepted query")
        result.append(CompletedFactCitationRecord(fact=stored.public, citation_chain=chain))
    return tuple(result)


def get_citation_chain(
    connection: DbConnection,
    fact_id: UUID,
    *,
    version_no: int,
) -> CitationChainRecord | None:
    """Explain one accepted fact through its exact decision, evidence, and source path."""

    if version_no < 1:
        raise ValueError("version_no must be at least one")
    rows = connection.execute(
        """
        SELECT fact_id, version_no, subject_id, predicate, object_id, qualifiers,
               valid_from, valid_to, date_unknown_reason, recorded_from, recorded_to,
               decision_id, run_id, fact_evidence_ids, claim_id, disposition,
               decided_at, semantic_digest, claim_evidence_ids, evidence_id,
               document_version_id, start_offset, end_offset, quoted_text, verdict,
               source_id, content_digest, blob_ref, published_at,
               published_at_unknown_reason, fetched_at, source_key, source_version,
               source_name, producer_use, config_hash, envelope, world_clock_as_of,
               checkpoint_verified_at
        FROM public.api_citation_paths
        WHERE fact_id = %s AND version_no = %s
        ORDER BY evidence_id
        """,
        (fact_id, version_no),
    ).fetchall()
    if not rows:
        return None
    first = rows[0]
    run_id = cast(UUID, first[12])
    evidence_spans: list[CitationEvidenceRecord] = []
    documents: dict[UUID, CitationDocumentRecord] = {}
    sources: dict[UUID, CitationSourceRecord] = {}
    for row in rows:
        evidence_spans.append(
            CitationEvidenceRecord(
                evidence_id=cast(UUID, row[19]),
                document_version_id=cast(UUID, row[20]),
                start_offset=cast(int, row[21]),
                end_offset=cast(int, row[22]),
                offset_coordinate_system="unicode_code_point",
                offset_interval="half_open",
                quoted_text=cast(str, row[23]),
                content_trust="untrusted_source_text",
                verdict=cast(str, row[24]),
            )
        )
        document_id = cast(UUID, row[20])
        source_id = cast(UUID, row[25])
        documents[document_id] = CitationDocumentRecord(
            document_version_id=document_id,
            source_id=source_id,
            content_digest=cast(str, row[26]),
            blob_ref=cast(str, row[27]),
            published_at=(
                None
                if row[28] is None
                else datetime.fromisoformat(cast(str, row[28]).replace("Z", "+00:00"))
            ),
            published_at_unknown_reason=cast(str | None, row[29]),
            fetched_at=cast(datetime, row[30]),
        )
        sources[source_id] = CitationSourceRecord(
            source_id=source_id,
            source_key=cast(str, row[31]),
            source_version=cast(int, row[32]),
            name=cast(str, row[33]),
            producer_use=cast(str, row[34]),
        )
    decision_id = cast(UUID, first[11])
    claim_id = cast(UUID, first[14])
    chain_id = _citation_chain_id(fact_id, version_no)
    envelope = first[36]
    if not isinstance(envelope, Mapping):
        raise RuntimeError("citation run has no completed envelope")
    record = CitationChainRecord(
        schema_version="1.0.0",
        citation_chain_id=chain_id,
        chain_digest="0" * 64,
        as_of=cast(datetime, first[37]),
        belief_as_of=cast(datetime, first[38]),
        assertion=CitationAssertionRecord(
            assertion_id=uuid5(_CITATION_NAMESPACE, f"assertion:{fact_id}:{version_no}"),
            text=f"{first[2]} {first[3]} {first[4]}",
            rendering="subject-predicate-object",
            fact_id=fact_id,
            fact_version_no=version_no,
        ),
        fact=CitationFactRecord(
            fact_id=cast(UUID, first[0]),
            version_no=cast(int, first[1]),
            decision_id=decision_id,
            run_id=run_id,
            valid_from=cast(date | None, first[6]),
            valid_to=cast(date | None, first[7]),
            date_unknown_reason=cast(str | None, first[8]),
            recorded_from=cast(datetime, first[9]),
            recorded_to=cast(datetime | None, first[10]),
            evidence_ids=_uuid_tuple(first[13], label="fact citation evidence"),
        ),
        decision=CitationDecisionRecord(
            decision_id=decision_id,
            fact_id=fact_id,
            fact_version_no=version_no,
            claim_id=claim_id,
            run_id=run_id,
            decided_at=cast(datetime, first[16]),
            disposition=cast(str, first[15]),
        ),
        claim=CitationClaimRecord(
            claim_id=claim_id,
            run_id=run_id,
            semantic_digest=cast(str, first[17]),
            evidence_ids=_uuid_tuple(first[18], label="claim citation evidence"),
        ),
        evidence_spans=tuple(evidence_spans),
        document_versions=tuple(documents[key] for key in sorted(documents, key=str)),
        sources=tuple(sources[key] for key in sorted(sources, key=str)),
        run=CitationRunRecord(
            run_id=run_id,
            config_hash=cast(str, first[35]),
            run_envelope_digest=_content_digest(dict(envelope), prefixed=True),
            world_clock_as_of=cast(datetime, first[37]),
            state="completed",
        ),
    )
    projection = cast(dict[str, object], _json_value(record))
    projection.pop("chain_digest")
    return CitationChainRecord(
        schema_version=record.schema_version,
        citation_chain_id=record.citation_chain_id,
        chain_digest=_content_digest(projection, prefixed=False),
        as_of=record.as_of,
        belief_as_of=record.belief_as_of,
        assertion=record.assertion,
        fact=record.fact,
        decision=record.decision,
        claim=record.claim,
        evidence_spans=record.evidence_spans,
        document_versions=record.document_versions,
        sources=record.sources,
        run=record.run,
    )


def get_completed_citation_chain(
    connection: DbConnection,
    citation_chain_id: UUID,
) -> CitationChainRecord | None:
    """Read one completed public chain through its persisted identity index.

    A chain identity is intentionally not reversible into a fact/version query.
    The index lookup is therefore always first; a known entry with no completed
    projection is distinct from an unknown identity.
    """

    row = connection.execute(
        """
        SELECT fact_id, version_no
        FROM public.api_citation_chain_index
        WHERE citation_chain_id = %s
        """,
        (citation_chain_id,),
    ).fetchone()
    if row is None:
        return None
    fact_id = cast(UUID, row[0])
    version_no = cast(int, row[1])
    record = get_citation_chain(connection, fact_id, version_no=version_no)
    if record is None:
        raise CitationChainNotCompletedError(
            "citation chain is known but has not completed public verification"
        )
    if record.citation_chain_id != citation_chain_id:
        raise RuntimeError("citation-chain index returned a mismatched chain identity")
    return record


def _previous_fact(
    connection: DbConnection,
    fact: _StoredFact,
) -> _StoredFact | None:
    row = connection.execute(
        f"""
        SELECT {_FACT_COLUMNS}
        FROM public.api_fact_versions
        WHERE fact_id = %s AND version_no < %s
        ORDER BY version_no DESC
        LIMIT 1
        """,
        (fact.public.fact_id, fact.public.version_no),
    ).fetchone()
    return None if row is None else _stored_fact(row)


def _delta_cause(fact: _StoredFact, previous: _StoredFact | None) -> DeltaCause:
    explicit = fact.explicit_cause
    if explicit is not None:
        normalized = explicit.replace("-", "_")
        if normalized in {"new_evidence", "re_evaluation", "policy_change", "correction"}:
            return cast(DeltaCause, normalized)
    if fact.change_op == "supersede" and previous is not None:
        if fact.public.evidence_ids == previous.public.evidence_ids:
            return "re_evaluation"
    return "new_evidence"


def _delta_change(
    connection: DbConnection,
    fact: _StoredFact,
) -> DeltaChangeRecord:
    previous = _previous_fact(connection, fact)
    reference = FactReferenceRecord(_identifier(fact.public.fact_id), fact.public.version_no)
    before = (
        None
        if previous is None
        else FactReferenceRecord(_identifier(previous.public.fact_id), previous.public.version_no)
    )
    change_type: DeltaChangeType
    if fact.change_op == "create":
        change_type = "created"
        before = None
        after: FactReferenceRecord | None = reference
    elif fact.change_op == "retire":
        change_type = "retired"
        after = None
    else:
        change_type = "superseded"
        after = reference
    prior_evidence = set(previous.public.evidence_ids) if previous is not None else set()
    evidence_added = tuple(
        _identifier(evidence_id)
        for evidence_id in fact.public.evidence_ids
        if evidence_id not in prior_evidence
    )
    return DeltaChangeRecord(
        change_id=str(fact.change_id),
        change_type=change_type,
        fact_before=before,
        fact_after=after,
        cause=_delta_cause(fact, previous),
        evidence_added=evidence_added,
        citations=tuple(
            DeltaCitationRecord(
                fact_id=_identifier(fact.public.fact_id),
                evidence_id=_identifier(evidence_id),
            )
            for evidence_id in fact.public.evidence_ids
        ),
        detected_at=fact.public.recorded_from,
        effective_at=fact.public.valid_from,
        effective_at_unknown_reason=(
            fact.date_unknown_reason if fact.public.valid_from is None else None
        ),
        policy_version=fact.policy_version,
        extractor_version=fact.extractor_version,
    )


def _delta_coverage(connection: DbConnection, entity_id: UUID) -> DeltaCoverageRecord:
    profile_coverage = _coverage(connection, entity_id)
    unresolved = tuple(
        DeltaUnresolvedCoverageRecord(subject_ref=str(entity_id), reason=reason)
        for reason in profile_coverage.unresolved
    )
    if (
        not profile_coverage.sources_checked
        and not profile_coverage.sources_overdue
        and not unresolved
    ):
        unresolved = (
            DeltaUnresolvedCoverageRecord(
                subject_ref=str(entity_id),
                reason="No eligible source coverage is retained for the requested scope.",
            ),
        )
    return DeltaCoverageRecord(
        checked_source_ids=tuple(str(value) for value in profile_coverage.sources_checked),
        overdue_source_ids=tuple(str(value) for value in profile_coverage.sources_overdue),
        unresolved=unresolved,
    )


def get_delta(
    connection: DbConnection,
    entity_id: UUID,
    *,
    start: datetime,
    end: datetime,
    temporal_view: TemporalView,
) -> DeltaRecord:
    """Return supported changes without conflating world and belief clocks."""

    _require_aware(start, name="start")
    _require_aware(end, name="end")
    if start >= end:
        raise ValueError("delta interval requires start to precede end")
    if temporal_view == "world":
        interval_predicate = """
          AND valid_from IS NOT NULL
          AND valid_from >= %s
          AND valid_from < %s
        """
        interval_parameters: tuple[date | datetime, date | datetime] = (
            start.date(),
            end.date(),
        )
    elif temporal_view == "belief":
        interval_predicate = """
          AND recorded_from >= %s
          AND recorded_from < %s
        """
        interval_parameters = (start, end)
    else:
        raise ValueError("temporal_view must be 'world' or 'belief'")
    rows = connection.execute(
        f"""
        SELECT {_FACT_COLUMNS}
        FROM public.api_fact_versions
        WHERE subject_id = %s
          AND COALESCE(change_op, '') <> 'maintain'
          {interval_predicate}
        ORDER BY recorded_from, fact_id, version_no
        """,
        (entity_id, *interval_parameters),
    ).fetchall()
    changes = tuple(_delta_change(connection, _stored_fact(row)) for row in rows)
    unknowns = tuple(
        DeltaUnknownRecord(
            path=f"/changes/{index}/effective_at",
            reason=change.effective_at_unknown_reason,
        )
        for index, change in enumerate(changes)
        if change.effective_at is None and change.effective_at_unknown_reason is not None
    )
    return DeltaRecord(
        kind="delta_result",
        from_=start,
        to=end,
        temporal_view=temporal_view,
        scope=DeltaScopeRecord(
            entity_refs=(_identifier(entity_id),),
            predicate_ids=(),
            jurisdictions=(),
        ),
        outcome="changes" if changes else "no_supported_change",
        changes=changes,
        unknowns=unknowns,
        coverage=_delta_coverage(connection, entity_id),
    )


__all__ = [
    "CompletedFactCitationRecord",
    "CitationChainRecord",
    "CitationContentRecord",
    "CompletedRunEnvelopeRecord",
    "CoverageRecord",
    "DeltaCoverageRecord",
    "DeltaChangeRecord",
    "DeltaRecord",
    "DeltaScopeRecord",
    "DeltaUnknownRecord",
    "DeltaUnresolvedCoverageRecord",
    "FactReadRecord",
    "ProfileRecord",
    "RunStatusRecord",
    "get_citation_chain",
    "get_completed_citation_chain",
    "get_citation_content",
    "list_completed_fact_citations",
    "get_completed_run_envelope",
    "get_delta",
    "get_fact_run_status",
    "get_profile",
    "get_run_status",
]
