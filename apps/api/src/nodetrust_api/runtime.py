"""Production composition for the loopback, accepted-knowledge HTTP service."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import os
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from nodetrust_contracts import (
    CitationChain,
    M1ArtifactAssemblyBundle,
    QueryAsk,
    QueryDelta,
    QueryDeltaRequest,
    QueryEntityProperties,
    QueryNeighborhood,
    QueryPath,
    QueryProfile,
    QueryScreen,
    QuerySearch,
    RunConfig,
    RunEnvelope,
)
from nodetrust_orchestration import (
    ArtifactMailbox,
    canonicalize_rfc8785,
    create_run_submission_port,
)
from nodetrust_sources import create_verified_blob_reader
from nodetrust_storage import CitationChainNotCompletedError, create_api_read_port

from nodetrust_api.main import create_app
from nodetrust_api.routes.audit import CitationChainNotReadyError

_MAX_RUN_CONFIG_BYTES = 1_000_000
_MAX_MAILBOX_ARTIFACT_BYTES = 1_000_000
_MAX_RETAINED_CONTENT_BYTES = 16 * 1024 * 1024
_STRICT_BLOB_REF = re.compile(r"blob:sha256:[0-9a-f]{64}\Z")
_STRICT_CONTENT_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_HTTP_TOKEN = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+\Z")
_RETAINED_CONTENT_CSP = "sandbox; default-src 'none'; base-uri 'none'; form-action 'none'"
_CONFIG_HASH_FIELDS = (
    "schema_version",
    "canonicalization_version",
    "software",
    "world_clock",
    "source_policy",
    "model_assignments",
    "extraction_policy",
    "resolution_policy",
    "adjudication_policy",
    "budgets",
    "semaphores",
    "orchestration",
    "storage",
    "recording",
    "scope",
)


class _StorageReadPort(Protocol):
    """Closed, high-level reads owned by the storage package."""

    def verify_ready(self) -> None: ...

    def get_profile(
        self,
        entity_id: UUID,
        *,
        valid_at: date,
        recorded_at: datetime,
    ) -> object: ...

    def get_delta(
        self,
        entity_id: UUID,
        *,
        start: datetime,
        end: datetime,
        temporal_view: str,
    ) -> object: ...

    def get_latest_fact_version(self, fact_id: UUID) -> int | None: ...

    def get_citation_chain(self, fact_id: UUID, *, version_no: int) -> object | None: ...

    def get_completed_citation_chain(self, citation_chain_id: UUID) -> object | None: ...

    def get_citation_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> object | None: ...

    def get_fact_run_status(self, fact_id: UUID, *, version_no: int) -> object | None: ...

    def get_completed_run_envelope(self, run_id: UUID) -> object | None: ...

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> object | None: ...

    def list_completed_fact_citations(
        self,
        *,
        as_of: datetime,
        temporal_view: str,
    ) -> Sequence[object]: ...

    def list_predicates(self) -> Sequence[Mapping[str, object]]: ...
    def get_entity_properties(
        self,
        entity_id: UUID,
        *,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> Mapping[str, object] | None: ...
    def search_entities(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> Sequence[Mapping[str, object]]: ...

    def get_neighborhood(
        self,
        entity_id: UUID,
        *,
        depth: int,
        world_as_of: datetime | None = None,
        belief_as_of: datetime | None = None,
    ) -> Mapping[str, object] | None: ...

    def get_graph_evidence(self, evidence_id: UUID) -> Mapping[str, object] | None: ...

    def describe_snapshot(self, snapshot_id: str) -> Mapping[str, object]: ...

    def list_experiment_runs(self, *, limit: int) -> Sequence[Mapping[str, object]]: ...

    def get_experiment_run(self, run_id: str) -> Mapping[str, object] | None: ...


class _RunSubmissionPort(Protocol):
    """Mailbox-only run submission and active-status boundary."""

    def start_run(self, request: object) -> object: ...

    def get_run(self, run_id: UUID) -> object | None: ...


class _PathReadPort(Protocol):
    """Authoritative PATH read capability, intentionally separate from storage reads."""

    def path(self, request: object) -> object: ...


class _ScreenReadPort(Protocol):
    """Authoritative SCREEN read capability, intentionally separate from storage reads."""

    def screen(self, request: object) -> object: ...


class _AskReadPort(Protocol):
    """Authoritative ASK read capability, intentionally separate from storage reads."""

    def ask(self, request: object) -> object: ...


class _VerifiedEvidenceReader(Protocol):
    """Pathless, read-only capability retained by the API adapter."""

    def read_verified(self, blob_ref: str, expected_content_digest: str) -> bytes: ...


class _PublicVerifiedBlobReader(Protocol):
    """Public Source-package reader shape used only by the composition adapter."""

    def read(self, blob_ref: str, *, expected_digest: str) -> bytes: ...


class _FactRunStatus(Protocol):
    """Minimal status needed to distinguish absent facts from pending projections."""

    run_id: UUID
    state: str
    verification_state: str | None


@dataclass(frozen=True, slots=True)
class _SelectedCitation:
    evidence_id: UUID
    document_version_id: UUID
    blob_ref: str
    content_digest: str


class _CitationClosureInvalid(RuntimeError):
    """An accepted citation projection was internally inconsistent."""


class _CitationIntegrityInvalid(RuntimeError):
    """A citation carried a malformed or mismatched content address."""


class _M1ArtifactAssemblyBundleInvalid(RuntimeError):
    """A storage snapshot did not satisfy the closed assembly boundary."""


@dataclass(frozen=True, slots=True)
class _VerifiedEvidenceReaderAdapter:
    """Rename the Source reader operation without exposing its concrete adapter."""

    _reader: _PublicVerifiedBlobReader = field(repr=False)

    def read_verified(self, blob_ref: str, expected_content_digest: str) -> bytes:
        return self._reader.read(blob_ref, expected_digest=expected_content_digest)


class _UnavailableEvidenceReader:
    """Fail-closed placeholder until a retained-blob mount is configured."""

    __slots__ = ()

    def read_verified(self, blob_ref: str, expected_content_digest: str) -> bytes:
        del blob_ref, expected_content_digest
        raise RuntimeError("retained evidence reader is unavailable")

    def __repr__(self) -> str:
        return "UnavailableEvidenceReader(reason='not-configured')"


class _UnavailableAcceptedKnowledgeQueries:
    """Fail closed until a configured authoritative query port is supplied.

    The runtime never broadens the storage capability or falls back to a derived graph
    merely to make a query appear to succeed.
    """

    __slots__ = ()

    @staticmethod
    def _unavailable(operation: str) -> NoReturn:
        raise HTTPException(
            status_code=503,
            detail={
                "code": f"{operation}_READ_MODEL_UNAVAILABLE",
                "next_option": (
                    f"Configure the authoritative Postgres {operation} read port, then retry."
                ),
            },
        )

    def path(self, request: object) -> object:
        del request
        return self._unavailable("PATH")

    def screen(self, request: object) -> object:
        del request
        return self._unavailable("SCREEN")

    def ask(self, request: object) -> object:
        del request
        return self._unavailable("ASK")


class _PostgresAcceptedKnowledgeQueries:
    """Mechanical M6 queries over the API role's completed-fact read capability."""

    __slots__ = ("_facts",)

    def __init__(self, facts: _StorageReadPort) -> None:
        self._facts = facts

    def _records(self, *, as_of: datetime, temporal_view: str) -> Sequence[object]:
        return self._facts.list_completed_fact_citations(
            as_of=as_of,
            temporal_view=temporal_view,
        )

    @staticmethod
    def _fact(record: object) -> object:
        return _attribute(record, "fact")

    @staticmethod
    def _chain(record: object) -> CitationChain:
        return _citation_response(_attribute(record, "citation_chain"))

    @staticmethod
    def _timestamp(value: object) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, date):
            raise RuntimeError("accepted fact has an invalid validity date")
        return datetime.combine(value, time.min, tzinfo=timezone.utc)

    @staticmethod
    def _id(fact: object, name: str) -> UUID:
        value = _attribute(fact, name)
        if not isinstance(value, UUID):
            raise RuntimeError("accepted fact has an invalid entity identity")
        return value

    @staticmethod
    def _predicate(fact: object) -> str:
        value = _attribute(fact, "predicate")
        if not isinstance(value, str) or not value:
            raise RuntimeError("accepted fact has an invalid predicate")
        return value

    @staticmethod
    def _version_no(fact: object) -> int:
        value = _attribute(fact, "version_no")
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise RuntimeError("accepted fact has an invalid version number")
        return value

    @staticmethod
    def _ownership_bounds(fact: object) -> tuple[float, float] | None:
        qualifiers = _attribute(fact, "qualifiers")
        if not isinstance(qualifiers, Mapping):
            return None
        if qualifiers.get("percentage_unknown_reason") is not None:
            return None
        lower_value = qualifiers.get("percentage_lower", qualifiers.get("percentage"))
        upper_value = qualifiers.get("percentage_upper", qualifiers.get("percentage"))

        def unit_share(value: object) -> float | None:
            if not isinstance(value, int | float) or isinstance(value, bool):
                return None
            number = float(value)
            if not math.isfinite(number) or number < 0 or number > 100:
                return None
            return number / 100 if number > 1 else number

        lower, upper = unit_share(lower_value), unit_share(upper_value)
        if lower is None or upper is None or lower > upper:
            return None
        return lower, upper

    def _hop(self, record: object, *, direction: str) -> dict[str, object]:
        fact = self._fact(record)
        return {
            "predicate": self._predicate(fact),
            "direction": direction,
            "valid_from": self._timestamp(_attribute(fact, "valid_from")),
            "valid_to": self._timestamp(_attribute(fact, "valid_to")),
            "citation_chain": self._chain(record),
        }

    def _exposure_derivation(
        self, route: Sequence[tuple[object, str]]
    ) -> tuple[dict[str, object], int]:
        lower, upper = 1.0, 1.0
        weakest_index = 0
        weakest_lower = float("inf")
        for index, (record, direction) in enumerate(route):
            fact = self._fact(record)
            if self._predicate(fact) != "OWNS" or direction != "forward":
                return (
                    {
                        "lower": 0.0,
                        "upper": 1.0,
                        "status": "indeterminate",
                        "contributing_hop_refs": [],
                        "reason": "missing_bounds",
                    },
                    index,
                )
            bounds = self._ownership_bounds(fact)
            if bounds is None:
                return (
                    {
                        "lower": 0.0,
                        "upper": 1.0,
                        "status": "indeterminate",
                        "contributing_hop_refs": [],
                        "reason": "missing_bounds",
                    },
                    index,
                )
            hop_lower, hop_upper = bounds
            lower *= hop_lower
            upper *= hop_upper
            if hop_lower < weakest_lower:
                weakest_lower, weakest_index = hop_lower, index
        determinate = lower == upper
        return (
            {
                "lower": lower,
                "upper": upper,
                "status": "determinate" if determinate else "indeterminate",
                "contributing_hop_refs": list(range(len(route))),
                "reason": None if determinate else "range_bounds",
            },
            weakest_index,
        )

    @staticmethod
    def _indeterminate_exposure(reason: str) -> dict[str, object]:
        return {
            "lower": 0.0,
            "upper": 1.0,
            "status": "indeterminate",
            "contributing_hop_refs": [],
            "reason": reason,
        }

    def path(self, request: object) -> object:
        if not isinstance(request, QueryPath) or request.document_type != "PATH_REQUEST":
            raise HTTPException(status_code=422, detail={"code": "PATH_REQUEST_REQUIRED"})
        as_of, temporal_view = request.as_of, request.temporal_view
        source_entity_ref, target_entity_ref = request.source_entity_ref, request.target_entity_ref
        if (
            not isinstance(as_of, datetime)
            or temporal_view not in {"world", "belief"}
            or not isinstance(source_entity_ref, UUID)
            or not isinstance(target_entity_ref, UUID)
        ):
            raise HTTPException(status_code=422, detail={"code": "PATH_REQUEST_REQUIRED"})
        records = sorted(
            self._records(as_of=as_of, temporal_view=temporal_view),
            key=lambda record: (
                str(_attribute(self._fact(record), "fact_id")),
                self._version_no(self._fact(record)),
            ),
        )
        known_entities = {
            entity_id
            for record in records
            for entity_id in (
                self._id(self._fact(record), "subject_id"),
                self._id(self._fact(record), "object_id"),
            )
        }
        frontier: list[tuple[UUID, list[tuple[object, str]], tuple[UUID, ...]]] = [
            (source_entity_ref, [], (source_entity_ref,))
        ]
        cycle_detected = False
        while frontier:
            current, route, ancestors = frontier.pop(0)
            if len(route) >= 12:
                continue
            for record in records:
                fact = self._fact(record)
                subject = self._id(fact, "subject_id")
                object_id = self._id(fact, "object_id")
                if current not in {subject, object_id}:
                    continue
                # Ownership is directional. Traversing it backward would turn an owned
                # company into an owner and can fabricate a shorter exposure route.
                if self._predicate(fact) == "OWNS" and current != subject:
                    continue
                next_entity = object_id if current == subject else subject
                if next_entity in ancestors:
                    cycle_detected = True
                    continue
                direction = "forward" if current == subject else "reverse"
                resolved_route = [*route, (record, direction)]
                if next_entity == target_entity_ref:
                    derivation, weakest_hop = self._exposure_derivation(resolved_route)
                    return QueryPath.model_validate(
                        {
                            "document_type": "PATH_RESULT",
                            "schema_version": "1.0.0",
                            "outcome": "determinate",
                            "ordered_hops": [
                                self._hop(route_record, direction=route_direction)
                                for route_record, route_direction in resolved_route
                            ],
                            "weakest_hop": weakest_hop,
                            "exposure_derivation": derivation,
                            "ambiguities": [],
                            "cycle": None,
                        }
                    )
                frontier.append((next_entity, resolved_route, (*ancestors, next_entity)))
        target_is_known = target_entity_ref in known_entities
        reason = (
            "unresolved_identity"
            if not target_is_known
            else "cycle_detected"
            if cycle_detected
            else "no_path"
        )
        return QueryPath.model_validate(
            {
                "document_type": "PATH_RESULT",
                "schema_version": "1.0.0",
                "outcome": "cycle_detected" if cycle_detected and target_is_known else "ambiguous",
                "ordered_hops": [],
                "weakest_hop": None,
                "exposure_derivation": self._indeterminate_exposure(reason),
                "ambiguities": [
                    "No completed accepted-fact path supports the requested connection."
                ],
                "cycle": {"reason": "cycle_detected"}
                if cycle_detected and target_is_known
                else None,
            }
        )

    def screen(self, request: object) -> object:
        if not isinstance(request, QueryScreen) or request.document_type != "SCREEN_REQUEST":
            raise HTTPException(status_code=422, detail={"code": "SCREEN_REQUEST_REQUIRED"})
        as_of = request.as_of
        if not isinstance(as_of, datetime):
            raise HTTPException(status_code=422, detail={"code": "SCREEN_REQUEST_REQUIRED"})
        records = self._records(as_of=as_of, temporal_view="belief")
        rows: list[dict[str, object]] = []
        first_inputs: dict[str, int] = {}
        for index, entity_ref in enumerate(request.entity_refs or []):
            try:
                entity_id = UUID(entity_ref)
            except ValueError:
                entity_id = None
            normalized_key = str(entity_id) if entity_id is not None else entity_ref.casefold()
            duplicate_of = first_inputs.get(normalized_key)
            if duplicate_of is not None:
                rows.append(
                    {
                        "input": entity_ref,
                        "normalized_input": str(entity_id) if entity_id is not None else entity_ref,
                        "duplicate_of": duplicate_of,
                        "outcome": "duplicate",
                        "priority": None,
                        "exposure": {"lower": 0, "upper": 1, "status": "indeterminate"},
                        "coverage": {
                            "sources_checked": [],
                            "unresolved": [f"Duplicate of input row {duplicate_of}."],
                        },
                        "citations": [],
                    }
                )
                continue
            first_inputs[normalized_key] = index
            malformed = entity_id is None and " " not in entity_ref and "-" in entity_ref
            matches = [
                record
                for record in records
                if entity_id is not None
                and entity_id
                in {
                    self._id(self._fact(record), "subject_id"),
                    self._id(self._fact(record), "object_id"),
                }
            ]
            citations = [self._chain(record) for record in matches]
            rows.append(
                {
                    "input": entity_ref,
                    "normalized_input": str(entity_id) if entity_id is not None else None,
                    "duplicate_of": None,
                    "outcome": "malformed" if malformed else "resolved" if matches else "unresolved",
                    "priority": 1 if matches else None,
                    "exposure": {"lower": 0, "upper": 1, "status": "indeterminate"},
                    "coverage": {
                        "sources_checked": sorted(
                            {
                                source.source_key
                                for citation in citations
                                for source in citation.sources
                            }
                        ),
                        "unresolved": []
                        if matches
                        else [
                            "Malformed identifier input."
                            if malformed
                            else "No completed accepted fact matches input."
                        ],
                    },
                    "citations": [] if malformed else citations,
                }
            )
        return QueryScreen.model_validate(
            {
                "document_type": "SCREEN_RESULT",
                "schema_version": "1.0.0",
                "rows": rows,
            }
        )

    def ask(self, request: object) -> object:
        if not isinstance(request, QueryAsk) or request.document_type != "ASK_REQUEST":
            raise HTTPException(status_code=422, detail={"code": "ASK_REQUEST_REQUIRED"})
        as_of, question = request.as_of, request.question
        if not isinstance(as_of, datetime) or not isinstance(question, str):
            raise HTTPException(status_code=422, detail={"code": "ASK_REQUEST_REQUIRED"})
        try:
            scope = {UUID(value) for value in request.scope or []}
        except ValueError:
            raise HTTPException(status_code=422, detail={"code": "ASK_SCOPE_INVALID"}) from None
        records = self._records(as_of=as_of, temporal_view="belief")
        question_terms = set(re.findall(r"[a-z0-9]+", question.casefold()))
        scope_overlap_is_not_evidence = bool(
            {"scope", "sharing", "shared", "prove"}.intersection(question_terms)
        )
        unsupported_request = bool(
            {"undisclosed", "predict", "prediction", "legal", "advice"}.intersection(
                question_terms
            )
        )
        ownership_request = bool(
            {"ownership", "owner", "owns", "stake"}.intersection(question_terms)
        )
        supported = [
            record
            for record in records
            if ownership_request
            and self._predicate(self._fact(record)) == "OWNS"
            and (
                not scope
                or {
                    self._id(self._fact(record), "subject_id"),
                    self._id(self._fact(record), "object_id"),
                }.issubset(scope)
            )
        ]
        if unsupported_request or scope_overlap_is_not_evidence or not supported:
            return QueryAsk.model_validate(
                {
                    "document_type": "ASK_RESULT",
                    "schema_version": "1.0.0",
                    "outcome": "abstain",
                    "assertions": [],
                    "abstention_reason": (
                        "Scope overlap is not evidence for the requested assertion."
                        if scope_overlap_is_not_evidence
                        else "No completed accepted fact supports this question."
                    ),
                    "missing_knowledge": [
                        "Accepted evidence for the requested assertion."
                    ],
                    "follow_up": ["Research an approved dated primary source."],
                }
            )
        citations = [self._chain(record) for record in supported]
        assertions = []
        for record, citation in zip(supported, citations, strict=True):
            fact = self._fact(record)
            predicate = _attribute(fact, "predicate")
            if not isinstance(predicate, str) or not predicate:
                raise RuntimeError("accepted fact has an invalid predicate")
            evidence_ids = _attribute(fact, "evidence_ids")
            if isinstance(evidence_ids, str | bytes) or not isinstance(evidence_ids, Sequence):
                raise RuntimeError("accepted fact has invalid evidence identifiers")
            assertions.append(
                {
                    "text": citation.assertion.text,
                    "fact_ids": [str(_attribute(fact, "fact_id"))],
                    "evidence_ids": [str(value) for value in evidence_ids],
                    "citations": [citation],
                }
            )
        return QueryAsk.model_validate(
            {
                "document_type": "ASK_RESULT",
                "schema_version": "1.0.0",
                "outcome": "answered",
                "assertions": assertions,
                "citations": citations,
                "abstention_reason": None,
                "missing_knowledge": [],
                "follow_up": [],
            }
        )


class RuntimeConfigurationError(ValueError):
    """Fail-closed configuration error safe to expose without a credential value."""


class RuntimeDatabaseUnavailable(RuntimeError):
    """The configured accepted-knowledge database did not pass its live probe."""


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    """Validated environment-owned API runtime settings."""

    database_url: str = field(repr=False)
    run_config_path: Path
    mailbox_root: Path
    host: str
    port: int
    retained_blob_root: Path | None = None

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> RuntimeSettings:
        values = os.environ if environment is None else environment
        database_url = values.get("NODETRUST_DATABASE_URL", "").strip()
        if not database_url:
            raise RuntimeConfigurationError("NODETRUST_DATABASE_URL is required")
        raw_run_config_path = values.get("NODETRUST_RUN_CONFIG_PATH", "").strip()
        if not raw_run_config_path:
            raise RuntimeConfigurationError("NODETRUST_RUN_CONFIG_PATH is required")
        raw_mailbox_root = values.get("NODETRUST_MAILBOX_ROOT", "").strip()
        if not raw_mailbox_root:
            raise RuntimeConfigurationError("NODETRUST_MAILBOX_ROOT is required")
        raw_blob_root = values.get("NODETRUST_RETAINED_BLOB_ROOT")
        retained_blob_root: Path | None = None
        if raw_blob_root is not None:
            if not raw_blob_root or raw_blob_root != raw_blob_root.strip():
                raise RuntimeConfigurationError(
                    "NODETRUST_RETAINED_BLOB_ROOT must be an exact non-empty path"
                )
            retained_blob_root = Path(raw_blob_root)

        host = values.get("NODETRUST_API_HOST", "127.0.0.1").strip()
        if not host:
            raise RuntimeConfigurationError("NODETRUST_API_HOST cannot be empty")
        raw_port = values.get("NODETRUST_API_PORT", "8000").strip()
        try:
            port = int(raw_port)
        except ValueError as error:
            raise RuntimeConfigurationError("NODETRUST_API_PORT must be an integer") from error
        if not 1 <= port <= 65_535:
            raise RuntimeConfigurationError("NODETRUST_API_PORT must be between 1 and 65535")
        return cls(
            database_url=database_url,
            run_config_path=Path(raw_run_config_path),
            mailbox_root=Path(raw_mailbox_root),
            host=host,
            port=port,
            retained_blob_root=retained_blob_root,
        )


def _read_bounded_regular_file(path: Path, *, max_bytes: int) -> bytes:
    """Read one regular file without following its final symlink."""

    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        raise RuntimeConfigurationError(
            "NODETRUST_RUN_CONFIG_PATH is not a readable file"
        ) from error
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise RuntimeConfigurationError("NODETRUST_RUN_CONFIG_PATH must be a regular file")
        if metadata.st_size > max_bytes:
            raise RuntimeConfigurationError("NODETRUST_RUN_CONFIG_PATH exceeds its byte limit")
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining:
            chunk = os.read(descriptor, min(remaining, 65_536))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        payload = b"".join(chunks)
        if len(payload) > max_bytes:
            raise RuntimeConfigurationError("NODETRUST_RUN_CONFIG_PATH exceeds its byte limit")
        return payload
    finally:
        os.close(descriptor)


def _canonical_run_config_hash(raw_config: dict[str, Any]) -> str:
    normalized = copy.deepcopy(raw_config)
    source_policy = cast(dict[str, Any], normalized["source_policy"])
    cast(list[dict[str, Any]], source_policy["adapters"]).sort(
        key=lambda item: cast(str, item["adapter"])
    )
    cast(list[str], source_policy["denied_adapters"]).sort()
    cast(list[dict[str, Any]], normalized["model_assignments"]).sort(
        key=lambda item: cast(str, item["role"])
    )
    semaphores = cast(dict[str, Any], normalized["semaphores"])
    cast(list[dict[str, Any]], semaphores["per_source"]).sort(
        key=lambda item: cast(str, item["adapter"])
    )
    scope = cast(dict[str, Any], normalized["scope"])
    cast(list[str], scope["feature_ids"]).sort()
    cast(list[str], scope["query_classes"]).sort()
    projection = {field_name: normalized[field_name] for field_name in _CONFIG_HASH_FIELDS}
    return hashlib.sha256(canonicalize_rfc8785(cast(Any, projection))).hexdigest()


def _load_run_config(path: Path) -> RunConfig:
    payload = _read_bounded_regular_file(path, max_bytes=_MAX_RUN_CONFIG_BYTES)
    try:
        decoded = payload.decode("utf-8")
        raw_config = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeConfigurationError(
            "NODETRUST_RUN_CONFIG_PATH must contain valid JSON"
        ) from error
    if not isinstance(raw_config, dict):
        raise RuntimeConfigurationError("NODETRUST_RUN_CONFIG_PATH must contain one JSON object")
    try:
        run_config = RunConfig.model_validate(raw_config)
    except ValueError as error:
        raise RuntimeConfigurationError(
            "NODETRUST_RUN_CONFIG_PATH is not a valid RunConfig"
        ) from error
    if run_config.canonicalization_version != "RFC8785-1.0.0":
        raise RuntimeConfigurationError("RunConfig canonicalization version is unsupported")
    if run_config.config_hash != _canonical_run_config_hash(cast(dict[str, Any], raw_config)):
        raise RuntimeConfigurationError("RunConfig canonical hash verification failed")
    return run_config


def _validated_mailbox_root(path: Path) -> Path:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise RuntimeConfigurationError(
            "NODETRUST_MAILBOX_ROOT is not an accessible directory"
        ) from error
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise RuntimeConfigurationError("NODETRUST_MAILBOX_ROOT must be a non-symlink directory")
    return path


def _stable_identity_factories(
    config_hash: str,
) -> tuple[Callable[[str], UUID], Callable[[str], UUID]]:
    namespace = uuid5(NAMESPACE_URL, f"urn:nodetrust:run-config:{config_hash}")

    def new_run_id(request_hash: str) -> UUID:
        return uuid5(namespace, f"run:{request_hash}")

    def new_task_id(request_hash: str) -> UUID:
        return uuid5(namespace, f"research-task:{request_hash}")

    return new_run_id, new_task_id


def _create_evidence_reader(settings: RuntimeSettings) -> _VerifiedEvidenceReader:
    root = settings.retained_blob_root
    if root is None:
        return _UnavailableEvidenceReader()
    try:
        reader = create_verified_blob_reader(root, max_bytes=_MAX_RETAINED_CONTENT_BYTES)
    except (TypeError, ValueError):
        raise RuntimeConfigurationError(
            "NODETRUST_RETAINED_BLOB_ROOT is not an accessible retained-blob root"
        ) from None
    return _VerifiedEvidenceReaderAdapter(cast(_PublicVerifiedBlobReader, reader))


def _create_public_ports(
    settings: RuntimeSettings,
    run_submission_port: _RunSubmissionPort | None = None,
) -> PostgresAcceptedKnowledgePorts:
    submission = run_submission_port
    mailbox = ArtifactMailbox(
        _validated_mailbox_root(settings.mailbox_root),
        max_artifact_bytes=_MAX_MAILBOX_ARTIFACT_BYTES,
    )
    if submission is None:
        run_config = _load_run_config(settings.run_config_path)
        new_run_id, new_task_id = _stable_identity_factories(run_config.config_hash)

        def recorded_at() -> datetime:
            value = run_config.world_clock.as_of
            if not isinstance(value, datetime):
                raise RuntimeConfigurationError("RunConfig world_clock.as_of is invalid")
            return value

        submission = create_run_submission_port(
            mailbox,
            run_config=run_config,
            recorded_at=recorded_at,
            new_run_id=new_run_id,
            new_task_id=new_task_id,
        )
    storage_read_port = create_api_read_port(settings.database_url)
    queries = _PostgresAcceptedKnowledgeQueries(storage_read_port)
    return PostgresAcceptedKnowledgePorts(
        storage_read_port=storage_read_port,
        run_submission_port=submission,
        path_port=queries,
        screen_port=queries,
        ask_port=queries,
        verified_blob_reader=_create_evidence_reader(settings),
        mvp_mailbox=mailbox,
    )


def _plain_value(value: object) -> object:
    """Copy only declared record/model data into a generated-contract payload."""

    dumper = getattr(value, "model_dump", None)
    if callable(dumper):
        return dumper(mode="python", by_alias=True)
    if is_dataclass(value) and not isinstance(value, type):
        return {
            field.name: _plain_value(getattr(value, field.name))
            for field in fields(value)
            if field.init
        }
    if isinstance(value, Mapping):
        return {str(key): _plain_value(child) for key, child in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_plain_value(child) for child in value]
    return value


def _record(value: object, *, label: str) -> dict[str, object]:
    payload = _plain_value(value)
    if not isinstance(payload, dict) or not all(isinstance(key, str) for key in payload):
        raise RuntimeError(f"{label} is not a closed record")
    return cast(dict[str, object], payload)


def _profile_response(value: object) -> QueryProfile:
    return QueryProfile.model_validate(_record(value, label="profile read model"))


def _delta_response(value: object) -> QueryDelta:
    payload = _record(value, label="delta read model")
    if "from_" in payload:
        payload["from"] = payload.pop("from_")
    return QueryDelta.model_validate(payload)


def _citation_response(value: object) -> CitationChain:
    return CitationChain.model_validate(_record(value, label="citation read model"))


def _run_response(value: object) -> RunEnvelope:
    payload = _record(value, label="run-envelope read model")
    payload.pop("run_envelope_digest", None)
    return RunEnvelope.model_validate(payload)


def _safe_assembly_relative_path(value: str) -> bool:
    """Accept only canonical relative POSIX artifact names, never blob locations."""

    if not value or "\\" in value:
        return False
    path = PurePosixPath(value)
    return (
        not path.is_absolute()
        and bool(path.parts)
        and all(part not in {".", ".."} for part in path.parts)
        and path.as_posix() == value
    )


def _same_assembly_dataset(left: object, right: object) -> bool:
    """Compare the two generated dataset projections without sharing their model type."""

    return (
        _attribute(left, "dataset_id") == _attribute(right, "dataset_id")
        and _attribute(left, "dataset_version") == _attribute(right, "dataset_version")
    )


def _m1_artifact_assembly_bundle_response(value: object) -> M1ArtifactAssemblyBundle:
    """Validate the one bounded closure returned by the public storage read port."""

    try:
        bundle = M1ArtifactAssemblyBundle.model_validate(
            _record(value, label="M1 artifact assembly bundle")
        )
    except (TypeError, ValueError, RuntimeError):
        raise _M1ArtifactAssemblyBundleInvalid("assembly bundle schema is invalid") from None

    semantic_projection = bundle.run_envelope.semantic_projection
    if (
        bundle.run_envelope.run_id != bundle.observed_status.run_id
        or bundle.run_envelope.config_hash != bundle.observed_status.config_hash
        or semantic_projection is None
        or semantic_projection.semantic_digest != bundle.observed_status.semantic_digest
        or bundle.run_envelope.state.state != "completed"
    ):
        raise _M1ArtifactAssemblyBundleInvalid("assembly bundle identity is invalid")

    artifact_refs = {
        artifact.evidence_id: (
            artifact.artifact_id,
            artifact.relative_path,
            artifact.digest_algorithm,
            artifact.digest,
            artifact.size_bytes,
        )
        for artifact in bundle.evidence_artifacts
    }
    if len(artifact_refs) != len(bundle.evidence_artifacts):
        raise _M1ArtifactAssemblyBundleInvalid("assembly evidence identifiers are ambiguous")
    for artifact in bundle.evidence_artifacts:
        if not _safe_assembly_relative_path(artifact.relative_path):
            raise _M1ArtifactAssemblyBundleInvalid("assembly evidence path is invalid")
        try:
            content = base64.b64decode(artifact.content_base64, validate=True)
        except ValueError:
            raise _M1ArtifactAssemblyBundleInvalid("assembly evidence encoding is invalid") from None
        if (
            len(content) != artifact.size_bytes
            or hashlib.sha256(content).hexdigest() != artifact.digest
        ):
            raise _M1ArtifactAssemblyBundleInvalid("assembly evidence integrity is invalid")

    for run_record in bundle.public_run_records:
        if (
            run_record.run_id != bundle.observed_status.run_id
            or run_record.config_hash != bundle.observed_status.config_hash
            or run_record.semantic_digest != bundle.observed_status.semantic_digest
            or not _same_assembly_dataset(run_record.dataset, bundle.observed_status.dataset)
            or run_record.evaluation_scope != bundle.observed_status.evaluation_scope
        ):
            raise _M1ArtifactAssemblyBundleInvalid("assembly run record identity is invalid")
        for fact in run_record.facts:
            for reference in fact.evidence_refs:
                if artifact_refs.get(reference.evidence_id) != (
                    reference.artifact_id,
                    reference.relative_path,
                    reference.digest_algorithm,
                    reference.digest,
                    reference.size_bytes,
                ):
                    raise _M1ArtifactAssemblyBundleInvalid(
                        "assembly evidence reference is invalid"
                    )

    for evaluation_record in bundle.public_evaluation_records:
        if (
            evaluation_record.run_id != bundle.observed_status.run_id
            or evaluation_record.config_hash != bundle.observed_status.config_hash
            or not _same_assembly_dataset(
                evaluation_record.dataset, bundle.observed_status.dataset
            )
        ):
            raise _M1ArtifactAssemblyBundleInvalid("assembly metric record identity is invalid")
    return bundle


def _attribute(value: object, name: str) -> object:
    try:
        return getattr(value, name)
    except (AttributeError, TypeError):
        raise _CitationClosureInvalid("citation field is unavailable") from None


def _uuid_attribute(value: object, name: str) -> UUID:
    candidate = _attribute(value, name)
    if not isinstance(candidate, UUID):
        raise _CitationClosureInvalid("citation identifier is invalid")
    return candidate


def _int_attribute(value: object, name: str) -> int:
    candidate = _attribute(value, name)
    if isinstance(candidate, bool) or not isinstance(candidate, int) or candidate < 1:
        raise _CitationClosureInvalid("citation version is invalid")
    return candidate


def _sequence_attribute(value: object, name: str) -> tuple[object, ...]:
    candidate = _attribute(value, name)
    if not isinstance(candidate, Sequence) or isinstance(candidate, (str, bytes, bytearray)):
        raise _CitationClosureInvalid("citation collection is invalid")
    return tuple(candidate)


def _uuid_sequence(value: object, name: str) -> tuple[UUID, ...]:
    candidates = _sequence_attribute(value, name)
    if not all(isinstance(candidate, UUID) for candidate in candidates):
        raise _CitationClosureInvalid("citation identifier collection is invalid")
    result = cast(tuple[UUID, ...], candidates)
    if len(result) != len(set(result)):
        raise _CitationClosureInvalid("citation identifier collection is ambiguous")
    return result


def _strict_content_address(document: object) -> tuple[str, str]:
    blob_ref = _attribute(document, "blob_ref")
    content_digest = _attribute(document, "content_digest")
    if (
        not isinstance(blob_ref, str)
        or _STRICT_BLOB_REF.fullmatch(blob_ref) is None
        or not isinstance(content_digest, str)
        or _STRICT_CONTENT_DIGEST.fullmatch(content_digest) is None
        or blob_ref != f"blob:{content_digest}"
    ):
        raise _CitationIntegrityInvalid("citation content address is invalid")
    return blob_ref, content_digest


def _citation_run_state(chain: object) -> tuple[UUID, str]:
    run = _attribute(chain, "run")
    run_id = _uuid_attribute(run, "run_id")
    state = _attribute(run, "state")
    if not isinstance(state, str) or not state:
        raise _CitationClosureInvalid("citation run state is invalid")
    return run_id, state


def _select_citation(
    chain: object,
    *,
    fact_id: UUID,
    version_no: int,
    evidence_id: UUID,
) -> _SelectedCitation | None:
    assertion = _attribute(chain, "assertion")
    fact = _attribute(chain, "fact")
    decision = _attribute(chain, "decision")
    claim = _attribute(chain, "claim")
    run_id, run_state = _citation_run_state(chain)

    fact_run_id = _uuid_attribute(fact, "run_id")
    fact_decision_id = _uuid_attribute(fact, "decision_id")
    decision_claim_id = _uuid_attribute(decision, "claim_id")
    claim_id = _uuid_attribute(claim, "claim_id")
    if (
        _uuid_attribute(assertion, "fact_id") != fact_id
        or _int_attribute(assertion, "fact_version_no") != version_no
        or _uuid_attribute(fact, "fact_id") != fact_id
        or _int_attribute(fact, "version_no") != version_no
        or _uuid_attribute(decision, "fact_id") != fact_id
        or _int_attribute(decision, "fact_version_no") != version_no
        or _uuid_attribute(decision, "decision_id") != fact_decision_id
        or decision_claim_id != claim_id
        or _attribute(decision, "disposition") != "accept"
        or _uuid_attribute(decision, "run_id") != run_id
        or _uuid_attribute(claim, "run_id") != run_id
        or fact_run_id != run_id
        or run_state != "completed"
    ):
        raise _CitationClosureInvalid("citation identity closure is invalid")

    fact_evidence_ids = _uuid_sequence(fact, "evidence_ids")
    claim_evidence_ids = _uuid_sequence(claim, "evidence_ids")
    spans = _sequence_attribute(chain, "evidence_spans")
    documents = _sequence_attribute(chain, "document_versions")
    sources = _sequence_attribute(chain, "sources")

    span_ids = tuple(_uuid_attribute(span, "evidence_id") for span in spans)
    fact_evidence_set = set(fact_evidence_ids)
    claim_evidence_set = set(claim_evidence_ids)
    span_id_set = set(span_ids)
    if (
        not span_ids
        or not fact_evidence_ids
        or not claim_evidence_ids
        or len(span_ids) != len(span_id_set)
        or len(fact_evidence_ids) != len(fact_evidence_set)
        or len(claim_evidence_ids) != len(claim_evidence_set)
        or span_id_set != fact_evidence_set | claim_evidence_set
    ):
        raise _CitationClosureInvalid("citation evidence is ambiguous")
    span_document_ids = tuple(_uuid_attribute(span, "document_version_id") for span in spans)
    if any(_attribute(span, "verdict") != "entailed" for span in spans):
        raise _CitationClosureInvalid("citation evidence is not entailed")

    document_ids = tuple(_uuid_attribute(document, "document_version_id") for document in documents)
    if len(document_ids) != len(set(document_ids)) or set(document_ids) != set(span_document_ids):
        raise _CitationClosureInvalid("citation document closure is invalid")

    source_ids = tuple(_uuid_attribute(source, "source_id") for source in sources)
    document_source_ids = tuple(_uuid_attribute(document, "source_id") for document in documents)
    if (
        len(source_ids) != len(set(source_ids))
        or set(source_ids) != set(document_source_ids)
        or any(_attribute(source, "producer_use") != "evidence" for source in sources)
    ):
        raise _CitationClosureInvalid("citation source closure is invalid")

    for document in documents:
        _strict_content_address(document)

    matching_spans = [span for span in spans if _uuid_attribute(span, "evidence_id") == evidence_id]
    if not matching_spans:
        return None
    if (
        len(matching_spans) != 1
        or evidence_id not in fact_evidence_ids
        or evidence_id not in claim_evidence_ids
    ):
        raise _CitationClosureInvalid("requested evidence is outside the accepted closure")

    selected_document_id = _uuid_attribute(matching_spans[0], "document_version_id")
    matching_documents = [
        document
        for document in documents
        if _uuid_attribute(document, "document_version_id") == selected_document_id
    ]
    if len(matching_documents) != 1:
        raise _CitationClosureInvalid("requested citation document is ambiguous")
    blob_ref, content_digest = _strict_content_address(matching_documents[0])
    return _SelectedCitation(
        evidence_id=evidence_id,
        document_version_id=selected_document_id,
        blob_ref=blob_ref,
        content_digest=content_digest,
    )


def _content_type(descriptor: object) -> str:
    media_type = _attribute(descriptor, "media_type")
    charset = _attribute(descriptor, "charset")
    if not isinstance(media_type, str):
        raise _CitationClosureInvalid("citation media type is invalid")
    components = media_type.split("/")
    if len(components) != 2 or any(
        _HTTP_TOKEN.fullmatch(component) is None for component in components
    ):
        raise _CitationClosureInvalid("citation media type is invalid")
    if charset is None:
        return media_type
    if not isinstance(charset, str) or _HTTP_TOKEN.fullmatch(charset) is None:
        raise _CitationClosureInvalid("citation charset is invalid")
    return f"{media_type}; charset={charset}"


class PostgresAcceptedKnowledgePorts:
    """Mechanically serialize complete records from capability-minimal public ports."""

    __slots__ = (
        "_ask_port",
        "_path_port",
        "_run_submission_port",
        "_screen_port",
        "_storage_read_port",
        "_verified_blob_reader",
        "_mvp_mailbox",
    )

    def __init__(
        self,
        *,
        storage_read_port: _StorageReadPort,
        run_submission_port: _RunSubmissionPort,
        path_port: _PathReadPort | None = None,
        screen_port: _ScreenReadPort | None = None,
        ask_port: _AskReadPort | None = None,
        verified_blob_reader: _VerifiedEvidenceReader | None = None,
        mvp_mailbox: ArtifactMailbox | None = None,
    ) -> None:
        self._storage_read_port = storage_read_port
        self._run_submission_port = run_submission_port
        default_queries = _PostgresAcceptedKnowledgeQueries(storage_read_port)
        self._path_port = path_port or default_queries
        self._screen_port = screen_port or default_queries
        self._ask_port = ask_port or default_queries
        self._verified_blob_reader = verified_blob_reader or _UnavailableEvidenceReader()
        self._mvp_mailbox = mvp_mailbox

    def __repr__(self) -> str:
        return "PostgresAcceptedKnowledgePorts(storage=public, submission=public)"

    def verify_ready(self) -> None:
        try:
            self._storage_read_port.verify_ready()
        except Exception:
            raise RuntimeDatabaseUnavailable("database readiness probe failed") from None

    def submit_research(self, names: list[str]) -> list[dict[str, str]]:
        """Publish names to the Producer mailbox; this API process never fetches or writes facts."""

        if self._mvp_mailbox is None:
            raise HTTPException(status_code=503, detail={"code": "RESEARCH_QUEUE_UNAVAILABLE"})
        outcomes: list[dict[str, str]] = []
        for name in names:
            key = hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()
            # The caller is handed an identity it can poll, so the run it is told about is the
            # run that happens. Minting it here rather than in the worker is what makes
            # `GET /runs/{id}` answerable the moment this call returns.
            run_id = uuid4()
            self._mvp_mailbox.publish(
                message_type="MvpResearchName",
                payload=canonicalize_rfc8785({"name": name, "run_id": str(run_id)}),
                producer_id="api",
                target_actor="mvp-register-researcher",
                entity_id=key,
                ordering_key=key,
            )
            outcomes.append({"name": name, "outcome": "queued", "run_id": str(run_id)})
        return outcomes

    def profile(self, request: QueryProfile) -> QueryProfile:
        if request.document_type != "PROFILE_REQUEST":
            raise HTTPException(status_code=422, detail={"code": "PROFILE_REQUEST_REQUIRED"})
        record = self._storage_read_port.get_profile(
            request.entity_ref,
            valid_at=request.as_of.date(),
            recorded_at=request.as_of,
        )
        return _profile_response(record)

    def delta(self, request: QueryDelta) -> QueryDelta:
        root = request.root
        if not isinstance(root, QueryDeltaRequest):
            raise HTTPException(status_code=422, detail={"code": "DELTA_REQUEST_REQUIRED"})
        if len(root.scope.entity_refs) != 1:
            raise HTTPException(status_code=422, detail={"code": "ONE_ENTITY_REQUIRED"})
        try:
            entity_id = UUID(root.scope.entity_refs[0])
        except ValueError as error:
            raise HTTPException(status_code=422, detail={"code": "ENTITY_ID_INVALID"}) from error
        record = self._storage_read_port.get_delta(
            entity_id,
            start=root.from_,
            end=root.to,
            temporal_view=root.temporal_view,
        )
        return _delta_response(record)

    def path(self, request: QueryPath) -> QueryPath:
        """Delegate PATH to its narrow, authoritative query capability."""

        return cast(QueryPath, self._path_port.path(request))

    def screen(self, request: QueryScreen) -> QueryScreen:
        """Delegate SCREEN without reconstructing results from a broad storage handle."""

        return cast(QueryScreen, self._screen_port.screen(request))

    def ask(self, request: QueryAsk) -> QueryAsk:
        """Delegate ASK while preserving explicit abstention and citations verbatim."""

        return cast(QueryAsk, self._ask_port.ask(request))

    def list_predicates(self) -> list[dict[str, object]]:
        """ADR-0064. The registry is the single source of every relationship label."""

        return [dict(predicate) for predicate in self._storage_read_port.list_predicates()]

    def entity_properties(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryEntityProperties:
        """Assemble CTR-038 from the read models, grouping connections by DOM-002 category."""

        record = self._storage_read_port.get_entity_properties(
            entity_ref, world_as_of=world_as_of, belief_as_of=belief_as_of
        )
        if record is None:
            raise HTTPException(status_code=404, detail={"code": "ENTITY_NOT_FOUND"})

        raw_connections = cast(Sequence[Mapping[str, object]], record["connections"])
        grouped: dict[str, list[dict[str, object]]] = {}
        for item in raw_connections:
            evidence_ids = [str(value) for value in cast(Sequence[object], item["evidence_ids"] or [])]
            if not evidence_ids:
                continue
            connection: dict[str, object] = {
                "fact_id": str(item["fact_id"]),
                "version_no": item["version_no"],
                "predicate": item["predicate"],
                "predicate_label": item["predicate_label"],
                "carries_share": bool(item.get("carries_share")),
                "direction": item["direction"],
                "neighbour_ref": str(item["neighbour_ref"]),
                "neighbour_label": item["neighbour_label"],
                "neighbour_type": item["neighbour_type"],
                "neighbour_designation_status": item["neighbour_designation_status"],
                "evidence_ids": evidence_ids,
                "valid_from": item["valid_from"],
                "valid_to": item["valid_to"],
            }
            connection["qualifiers"] = item.get("qualifiers") or {}
            if item.get("role_title"):
                connection["role_title"] = item["role_title"]
            if item.get("percentage") is not None:
                connection["percentage"] = float(cast(float, item["percentage"]))
            else:
                connection["percentage_unknown_reason"] = (
                    item.get("percentage_unknown_reason")
                    or "This relationship does not express an ownership share."
                )
            grouped.setdefault(str(item["predicate_category"]), []).append(connection)

        entity = dict(cast(Mapping[str, object], record["entity"]))
        entity["entity_ref"] = str(entity["entity_ref"])
        entity["label_evidence_id"] = str(entity["label_evidence_id"])

        return QueryEntityProperties.model_validate(
            {
                "document_type": "ENTITY_PROPERTIES_RESULT",
                "schema_version": "1.0.0",
                "entity_ref": str(entity_ref),
                "as_of": world_as_of,
                "entity": entity,
                "properties": [
                    {
                        "group": item["group"],
                        "key": item["key"],
                        "label": str(item["key"]).replace("_", " ").capitalize(),
                        "value": item["value"],
                        "evidence_id": str(item["evidence_id"]),
                        "valid_from": item["valid_from"],
                        "valid_to": item["valid_to"],
                    }
                    for item in cast(Sequence[Mapping[str, object]], record["properties"])
                ],
                "connection_groups": [
                    {"category": category, "count": len(items), "connections": items}
                    for category, items in sorted(grouped.items())
                ],
                # Designations and unresolved candidates are surfaced through the connection
                # groups and the entity header until the OFAC candidate store is read here.
                "designations": [],
                "unresolved_candidates": [],
                "citations": [
                    {
                        "source_ref": str(item["source_ref"]),
                        "source_name": item["source_name"] or "Unnamed source",
                        "document_version_ref": str(item["document_version_ref"]),
                        "retrieved_at": world_as_of,
                        "locator": item["locator"],
                        "evidence_ids": [str(item["evidence_id"])],
                    }
                    for item in cast(Sequence[Mapping[str, object]], record["citations"])
                ],
                "history": [
                    {
                        "fact_id": str(item["fact_id"]),
                        "version_no": item["version_no"],
                        "predicate": item["predicate"],
                        "predicate_label": item["predicate_label"],
                        "status": item["status"],
                        "recorded_from": item["recorded_from"],
                        "recorded_to": item["recorded_to"],
                        "evidence_ids": [
                            str(value)
                            for value in cast(Sequence[object], item["evidence_ids"] or [])
                        ] or [str(entity["label_evidence_id"])],
                    }
                    for item in cast(Sequence[Mapping[str, object]], record["history"])
                ],
            }
        )

    def search(
        self,
        query: str,
        *,
        limit: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QuerySearch:
        # `as_of` used to be accepted and discarded, so the route advertised a temporal
        # selector it did not honour. Both clocks now reach storage (DOM-003).
        matches = self._storage_read_port.search_entities(
            query, limit=limit, world_as_of=world_as_of, belief_as_of=belief_as_of
        )
        serialized = [
            {
                **dict(match),
                "entity_ref": str(match["entity_ref"]),
                "evidence_id": str(match["evidence_id"]),
            }
            for match in matches
        ]
        # BEH-041: the rail groups by CTR-001 kind, so the counts are contract, not UI state.
        kind_counts: dict[str, int] = {}
        for match in serialized:
            kind = str(match["entity_type"])
            kind_counts[kind] = kind_counts.get(kind, 0) + 1
        return QuerySearch.model_validate(
            {
                "document_type": "SEARCH_RESULT",
                "schema_version": "1.1.0",
                "outcome": "matched" if serialized else "no_match",
                "matches": serialized,
                "kind_counts": kind_counts,
            }
        )

    def neighborhood(
        self,
        entity_ref: UUID,
        *,
        depth: int,
        world_as_of: datetime,
        belief_as_of: datetime,
    ) -> QueryNeighborhood:
        result = self._storage_read_port.get_neighborhood(
            entity_ref, depth=depth, world_as_of=world_as_of, belief_as_of=belief_as_of
        )
        if result is None:
            raise HTTPException(status_code=404, detail={"code": "ENTITY_NOT_FOUND"})
        return QueryNeighborhood.model_validate(
            {
                "document_type": "NEIGHBORHOOD_RESULT",
                "schema_version": "1.1.0",
                "entity_ref": str(entity_ref),
                "as_of": world_as_of,
                "depth": depth,
                "nodes": [
                    {**dict(node), "entity_ref": str(node["entity_ref"]), "label_evidence_id": str(node["label_evidence_id"])}
                    for node in cast(Sequence[Mapping[str, object]], result["nodes"])
                ],
                "edges": [
                    {
                        **dict(edge),
                        "fact_id": str(edge["fact_id"]),
                        "from_entity_ref": str(edge["from_entity_ref"]),
                        "to_entity_ref": str(edge["to_entity_ref"]),
                        "evidence_ids": [str(item) for item in cast(Sequence[object], edge["evidence_ids"])],
                    }
                    for edge in cast(Sequence[Mapping[str, object]], result["edges"])
                ],
                "truncated": False,
            }
        )

    def graph_evidence(self, evidence_id: UUID) -> dict[str, object] | None:
        evidence = self._storage_read_port.get_graph_evidence(evidence_id)
        return None if evidence is None else {**dict(evidence), "evidence_id": str(evidence_id)}

    def describe_snapshot(self, snapshot_id: str) -> dict[str, object]:
        return dict(self._storage_read_port.describe_snapshot(snapshot_id))

    def list_experiment_runs(self, *, limit: int = 50) -> list[dict[str, object]]:
        return [dict(run) for run in self._storage_read_port.list_experiment_runs(limit=limit)]

    def get_experiment_run(self, run_id: str) -> dict[str, object] | None:
        run = self._storage_read_port.get_experiment_run(run_id)
        return None if run is None else dict(run)

    def explain_fact(self, fact_id: UUID, version: int | None) -> CitationChain:
        resolved_version = (
            self._storage_read_port.get_latest_fact_version(fact_id) if version is None else version
        )
        if resolved_version is None:
            raise HTTPException(status_code=404, detail={"code": "FACT_NOT_FOUND"})
        chain = self._storage_read_port.get_citation_chain(
            fact_id,
            version_no=resolved_version,
        )
        if chain is None:
            status_record = self._storage_read_port.get_fact_run_status(
                fact_id,
                version_no=resolved_version,
            )
            if status_record is None:
                raise HTTPException(status_code=404, detail={"code": "FACT_NOT_FOUND"})
            status = cast(_FactRunStatus, status_record)
            if status.state == "completed":
                raise HTTPException(
                    status_code=503,
                    detail={
                        "code": "CITATION_CHAIN_READ_MODEL_INCOMPLETE",
                        "run_id": str(status.run_id),
                        "next_option": "Rebuild the citation read model, then retry.",
                    },
                )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "CITATION_CHAIN_NOT_READY",
                    "run_id": str(status.run_id),
                    "run_state": status.state,
                    "verification_state": status.verification_state,
                    "next_option": "Retry after checkpoint verification completes.",
                },
            )
        return _citation_response(chain)

    def get_completed_citation_chain(
        self,
        citation_chain_id: str,
    ) -> dict[str, object] | None:
        """Return one completed audit chain through its persisted public identity."""

        try:
            chain_id = UUID(citation_chain_id)
        except ValueError:
            return None
        try:
            chain = self._storage_read_port.get_completed_citation_chain(chain_id)
        except CitationChainNotCompletedError:
            raise CitationChainNotReadyError(
                "citation chain is known but has not completed public verification"
            ) from None
        if chain is None:
            return None
        return cast(dict[str, object], _citation_response(chain).model_dump(mode="json"))

    def evidence_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> Response:
        chain = self._storage_read_port.get_citation_chain(fact_id, version_no=version_no)
        if chain is None:
            raise HTTPException(status_code=404, detail={"code": "EVIDENCE_CONTENT_NOT_FOUND"})

        try:
            run_id, run_state = _citation_run_state(chain)
        except _CitationClosureInvalid:
            raise HTTPException(
                status_code=503, detail={"code": "CITATION_CHAIN_INVALID"}
            ) from None
        if run_state != "completed":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "EVIDENCE_CONTENT_NOT_READY",
                    "run_id": str(run_id),
                    "run_state": run_state,
                    "next_option": "Retry after checkpoint verification completes.",
                },
            )

        try:
            selected = _select_citation(
                chain,
                fact_id=fact_id,
                version_no=version_no,
                evidence_id=evidence_id,
            )
        except _CitationIntegrityInvalid:
            raise HTTPException(
                status_code=503,
                detail={"code": "RETAINED_EVIDENCE_INTEGRITY_FAILURE"},
            ) from None
        except _CitationClosureInvalid:
            raise HTTPException(
                status_code=503, detail={"code": "CITATION_CHAIN_INVALID"}
            ) from None
        if selected is None:
            raise HTTPException(status_code=404, detail={"code": "EVIDENCE_CONTENT_NOT_FOUND"})

        descriptor = self._storage_read_port.get_citation_content(
            fact_id,
            version_no=version_no,
            evidence_id=evidence_id,
        )
        if descriptor is None:
            raise HTTPException(
                status_code=503,
                detail={"code": "CITATION_CONTENT_READ_MODEL_INCOMPLETE"},
            )
        try:
            descriptor_matches = (
                _uuid_attribute(descriptor, "evidence_id") == selected.evidence_id
                and _uuid_attribute(descriptor, "document_version_id")
                == selected.document_version_id
                and _attribute(descriptor, "blob_ref") == selected.blob_ref
                and _attribute(descriptor, "content_digest") == selected.content_digest
            )
            response_content_type = _content_type(descriptor)
        except _CitationClosureInvalid:
            descriptor_matches = False
            response_content_type = ""
        if not descriptor_matches:
            raise HTTPException(status_code=503, detail={"code": "CITATION_CONTENT_INVALID"})

        try:
            payload = self._verified_blob_reader.read_verified(
                selected.blob_ref,
                selected.content_digest,
            )
        except Exception:
            raise HTTPException(
                status_code=503,
                detail={"code": "RETAINED_EVIDENCE_UNAVAILABLE"},
            ) from None
        if (
            not isinstance(payload, bytes)
            or f"sha256:{hashlib.sha256(payload).hexdigest()}" != selected.content_digest
        ):
            raise HTTPException(
                status_code=503,
                detail={"code": "RETAINED_EVIDENCE_INTEGRITY_FAILURE"},
            )
        return Response(
            content=payload,
            headers={
                "content-type": response_content_type,
                "content-disposition": "attachment",
                "x-content-type-options": "nosniff",
                "content-security-policy": _RETAINED_CONTENT_CSP,
            },
        )

    def start_run(self, request: QueryProfile) -> RunEnvelope:
        return _run_response(self._run_submission_port.start_run(request))

    def get_run(self, run_id: UUID) -> RunEnvelope:
        completed = self._storage_read_port.get_completed_run_envelope(run_id)
        if completed is not None:
            return _run_response(completed)
        active = self._run_submission_port.get_run(run_id)
        if active is not None:
            return _run_response(active)
        raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> M1ArtifactAssemblyBundle:
        """Expose only a validated, completed bundle from the public read port."""

        bundle = self._storage_read_port.get_m1_artifact_assembly_bundle(run_id)
        if bundle is None:
            raise HTTPException(status_code=404, detail={"code": "RUN_NOT_FOUND"})
        try:
            return _m1_artifact_assembly_bundle_response(bundle)
        except _M1ArtifactAssemblyBundleInvalid:
            raise HTTPException(
                status_code=503,
                detail={"code": "M1_ARTIFACT_ASSEMBLY_BUNDLE_INVALID"},
            ) from None


def create_runtime_app(
    settings: RuntimeSettings,
    ports: PostgresAcceptedKnowledgePorts | None = None,
    *,
    run_submission_port: _RunSubmissionPort | None = None,
) -> FastAPI:
    """Compose the FastAPI app from public, capability-minimal package ports."""

    runtime_ports = ports
    if runtime_ports is None:
        runtime_ports = _create_public_ports(settings, run_submission_port)
    app = create_app(runtime_ports)
    from nodetrust_storage import create_intelligence_store

    from nodetrust_api.routes.intelligence import create_intelligence_router
    app.router.routes.extend(create_intelligence_router(
        create_intelligence_store(settings.database_url)
    ).routes)

    from nodetrust_api.routes.workbench import create_workbench_router
    workbench_root = Path(os.environ.get("NODETRUST_WORKBENCH_ROOT", str(settings.mailbox_root / "workbench")))
    app.router.routes.extend(create_workbench_router(workbench_root, settings.database_url).routes)

    @app.get("/readyz")
    def readiness() -> dict[str, str]:
        try:
            runtime_ports.verify_ready()
        except RuntimeDatabaseUnavailable as error:
            raise HTTPException(status_code=503, detail={"code": "DATABASE_UNAVAILABLE"}) from error
        return {"status": "ready"}

    return app


def serve(
    settings: RuntimeSettings | None = None,
    ports: PostgresAcceptedKnowledgePorts | None = None,
) -> None:
    """Probe dependencies and run the production server with loopback-safe defaults."""

    try:
        resolved = settings or RuntimeSettings.from_environment()
        runtime_ports = ports or _create_public_ports(resolved)
        runtime_ports.verify_ready()
        app = create_runtime_app(resolved, runtime_ports)
    except (RuntimeConfigurationError, RuntimeDatabaseUnavailable) as error:
        raise SystemExit(str(error)) from None
    uvicorn.run(app, host=resolved.host, port=resolved.port)


__all__ = [
    "PostgresAcceptedKnowledgePorts",
    "RuntimeConfigurationError",
    "RuntimeDatabaseUnavailable",
    "RuntimeSettings",
    "create_runtime_app",
    "serve",
]
