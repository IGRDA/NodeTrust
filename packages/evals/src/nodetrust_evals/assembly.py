"""Closed, bounded assembly of public MIL-1 scorer artifacts."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from uuid import UUID

from ._errors import EvaluationContractError

_SHA256_LENGTH = 64
_MAX_COLLECTION_ITEMS = 10_000
_MAX_RETAINED_EVIDENCE_BYTES = 1_099_511_627_776
_TIER_ORDER = {"T0": 0, "T1": 1, "T2": 2, "T3": 3}
_QUADRANT_ORDER = {"①": 0, "②": 1, "③": 2, "④": 3}
_CHECKPOINT_TRUE_FIELDS = (
    "transaction_high_water_durable",
    "artifact_digests_verified",
    "postgres_archive_verified",
    "closed_manifest_verified",
    "encryption_verified",
    "distinct_medium_verified",
    "second_medium_read_back_verified",
    "manifest_published_last",
    "directory_synced",
)
_PROHIBITED_EXACT_KEYS = frozenset(
    {
        "api_key",
        "authorization",
        "bearer_token",
        "client_secret",
        "cookie",
        "credential",
        "credentials",
        "expected_answer",
        "gold_fact",
        "gold_facts",
        "gold_label",
        "gold_labels",
        "ground_truth",
        "held_out_entities",
        "id_token",
        "password",
        "private_key",
        "provider_token",
        "proxy_authorization",
        "reference_answer",
        "reference_answers",
        "refresh_token",
        "reviewer_notes",
        "sealed_case",
        "sealed_cases",
        "sealed_row",
        "sealed_rows",
        "secret",
        "set_cookie",
        "token",
    }
)
_PROHIBITED_COLLAPSED_KEYS = frozenset(key.replace("_", "") for key in _PROHIBITED_EXACT_KEYS)


@dataclass(frozen=True, slots=True)
class _ArtifactReference:
    artifact_type: str
    artifact_id: str
    digest: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class _EvidenceReference:
    evidence_id: str
    artifact_id: str
    relative_path: str
    digest: str
    size_bytes: int


def assemble_real_run_records(
    *,
    run_id: str,
    config_hash: str,
    dataset_version: str,
    claims: Sequence[Mapping[str, object]],
    decision_events: Sequence[Mapping[str, object]],
    fact_versions: Sequence[Mapping[str, object]],
) -> tuple[dict[str, object], ...]:
    """Assemble T0/T1 public metric records from one completed run's real inputs (T055).

    Deliberately T0/T1 only, both quadrant ② (deterministic, no ground truth): every metric
    here is computed from the run's own committed rows, needs no reference set and no judge.
    A genuine "public T2" metric (EVAL-001) compares against a public reference — OpenSanctions
    or GLEIF minimum-recall — which this run has no such comparison wired for yet; claiming one
    without it would be exactly the kind of unusable, untagged number EVAL-008 warns against.
    """

    if not isinstance(run_id, str) or not run_id.strip():
        raise EvaluationContractError("run_id must be nonblank")
    config_hash = _sha256(config_hash, "config_hash")
    if not isinstance(dataset_version, str) or not dataset_version.strip():
        raise EvaluationContractError("dataset_version must be nonblank")

    def _record(name: str, value: float, *, tier: str, quadrant: str, unit: str) -> dict[str, object]:
        if tier not in _TIER_ORDER:
            raise EvaluationContractError("metric tier is not recognised")
        if quadrant not in _QUADRANT_ORDER:
            raise EvaluationContractError("metric quadrant is not recognised")
        if not math.isfinite(value):
            raise EvaluationContractError("metric value must be finite")
        return {
            "name": name,
            "value": value,
            "unit": unit,
            "tier": tier,
            "quadrant": quadrant,
            "dimensions": {
                "run_id": run_id,
                "config_hash": config_hash,
                "dataset_version": dataset_version,
            },
        }

    decisions_by_claim: dict[str, list[Mapping[str, object]]] = {}
    for decision in decision_events:
        claim_id = decision.get("claim_id")
        if isinstance(claim_id, str):
            decisions_by_claim.setdefault(claim_id, []).append(decision)

    # T0/②: every claim this run produced has exactly one DecisionEvent. `commit_claimset`
    # already enforces this bijection at commit time (0033); re-observing it here is a free,
    # always-on check that the assembled record set itself did not lose or duplicate one.
    claim_ids: list[str] = []
    for claim in claims:
        raw_claim_id = claim.get("claim_id")
        if isinstance(raw_claim_id, str):
            claim_ids.append(raw_claim_id)
    missing_or_duplicated = sum(
        1 for claim_id in claim_ids if len(decisions_by_claim.get(claim_id, [])) != 1
    )

    # T0/②: ADR-0038 judge independence, re-observed from the committed rows rather than
    # trusted from the composition that produced them.
    provider_collisions = 0
    for claim in claims:
        claim_id = claim.get("claim_id")
        extractor_provider = claim.get("extractor_provider")
        if not isinstance(claim_id, str) or not isinstance(extractor_provider, str):
            continue
        for decision in decisions_by_claim.get(claim_id, []):
            adjudicator_model = decision.get("adjudicator_model")
            judge_provider = (
                adjudicator_model.get("provider")
                if isinstance(adjudicator_model, Mapping)
                else None
            )
            if (
                isinstance(judge_provider, str)
                and judge_provider.casefold() == extractor_provider.casefold()
            ):
                provider_collisions += 1

    accepted = sum(1 for fact in fact_versions if fact.get("status") == "accepted")

    return (
        _record(
            "real_run_claim_decision_bijection_violations",
            float(missing_or_duplicated),
            tier="T0",
            quadrant="②",
            unit="claims",
        ),
        _record(
            "real_run_judge_extractor_provider_collisions",
            float(provider_collisions),
            tier="T0",
            quadrant="②",
            unit="decisions",
        ),
        _record(
            "real_run_accepted_fact_count",
            float(accepted),
            tier="T1",
            quadrant="②",
            unit="facts",
        ),
    )


def assemble_m1_run_artifact(
    *,
    run_envelope: Mapping[str, object],
    observed_status: Mapping[str, object],
    public_run_records: Sequence[Mapping[str, object]],
    public_evaluation_records: Sequence[Mapping[str, object]],
    retained_evidence_root: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
) -> Path:
    """Validate and atomically publish one deterministic public MIL-1 artifact.

    All inputs are already-observed public values.  The assembler deliberately has no
    repository, database, network, or scorer capability.
    """

    envelope = _mapping(run_envelope, "run envelope")
    status_record = _mapping(observed_status, "observed status")
    run_records = _mapping_sequence(public_run_records, "public run records")
    evaluation_records = _mapping_sequence(
        public_evaluation_records,
        "public evaluation records",
    )

    run_id, config_hash, semantic_digest, artifacts = _validate_completed_envelope(envelope)
    _validate_observed_status(
        status_record,
        envelope=envelope,
        run_id=run_id,
        config_hash=config_hash,
        semantic_digest=semantic_digest,
    )
    dataset = _dataset_identity(status_record.get("dataset"), "observed status")
    tier_quadrants = _scope_identity(
        status_record.get("evaluation_scope"),
        "observed status evaluation scope",
    )

    evidence_references = _validate_run_records(
        run_records,
        run_id=run_id,
        config_hash=config_hash,
        semantic_digest=semantic_digest,
        dataset=dataset,
        tier_quadrants=tier_quadrants,
        artifacts=artifacts,
    )
    _validate_evaluation_records(
        evaluation_records,
        run_id=run_id,
        config_hash=config_hash,
        semantic_digest=semantic_digest,
        dataset=dataset,
        tier_quadrants=tier_quadrants,
        evidence_ids=frozenset(ref.evidence_id for ref in evidence_references),
        artifact_ids=frozenset(artifacts),
    )

    retained_evidence = _load_retained_evidence(
        retained_evidence_root,
        evidence_references,
    )
    payload: dict[str, object] = {
        "run_envelope": _sanitize(envelope),
        "observed_status": _sanitize(status_record),
        "public_run_records": [_sanitize(record) for record in run_records],
        "public_evaluation_records": [_sanitize(record) for record in evaluation_records],
        "retained_evidence": retained_evidence,
    }
    payload_digest = hashlib.sha256(_canonical_json(payload)).hexdigest()
    manifest: dict[str, object] = {
        "schema_version": "1.0.0",
        "artifact_type": "mil1_run_artifact",
        "canonicalization": "RFC8785",
        "digest_algorithm": "sha256",
        "run_id": run_id,
        "config_hash": config_hash,
        "semantic_digest": semantic_digest,
        "dataset": dataset,
        "tier_quadrants": [
            {"tier": tier, "quadrant": quadrant} for tier, quadrant in tier_quadrants
        ],
        "payload_digest": payload_digest,
    }
    document: dict[str, object] = {
        "manifest": manifest,
        "manifest_digest": hashlib.sha256(_canonical_json(manifest)).hexdigest(),
        "payload": payload,
    }
    artifact_bytes = _canonical_json(document)
    destination = _output_destination(output_path)
    _publish_atomic(destination, artifact_bytes)
    return destination


def _validate_completed_envelope(
    envelope: Mapping[str, object],
) -> tuple[str, str, str, dict[str, _ArtifactReference]]:
    run_id = _uuid(envelope.get("run_id"), "run envelope run identity")
    config_hash = _sha256(envelope.get("config_hash"), "run envelope config identity")
    state = _mapping(envelope.get("state"), "run envelope state")
    if state.get("state") != "completed":
        raise EvaluationContractError("run envelope state must be completed")
    verification = _mapping(
        state.get("checkpoint_verification"),
        "completed run checkpoint verification",
    )
    for field in _CHECKPOINT_TRUE_FIELDS:
        if verification.get(field) is not True:
            raise EvaluationContractError(
                "completed run checkpoint verification must be closed and verified"
            )
    _uuid(verification.get("checkpoint_id"), "completed run checkpoint identity")
    if verification.get("failure_domain") != "physically_distinct_encrypted_local_medium":
        raise EvaluationContractError("completed run checkpoint failure domain is invalid")

    coverage = _mapping(envelope.get("coverage"), "run envelope coverage")
    if coverage.get("status") != "complete":
        raise EvaluationContractError("completed run coverage must be complete")
    scope_total = _integer(coverage.get("scope_total"), "completed run coverage scope")
    checked = _integer(coverage.get("checked"), "completed run coverage checked count")
    failed = _integer(coverage.get("failed"), "completed run coverage failure count")
    unresolved = _integer(
        coverage.get("unresolved"),
        "completed run coverage unresolved count",
    )
    open_questions = _sequence(
        coverage.get("open_questions"),
        "completed run coverage open questions",
    )
    if (
        scope_total < 1
        or checked != scope_total
        or failed != 0
        or unresolved != 0
        or open_questions
    ):
        raise EvaluationContractError("completed run coverage accounting is not closed")
    semantic_projection = _mapping(
        envelope.get("semantic_projection"),
        "completed run semantic projection",
    )
    semantic_digest = _sha256(
        semantic_projection.get("semantic_digest"),
        "run semantic digest identity",
    )
    semantic_artifact_id = _uuid(
        semantic_projection.get("artifact_id"),
        "semantic artifact identity",
    )
    if semantic_projection.get("canonicalization") != "RFC8785":
        raise EvaluationContractError("semantic projection canonicalization must be RFC8785")
    if semantic_projection.get("digest_algorithm") != "sha256":
        raise EvaluationContractError("semantic projection digest algorithm must be sha256")

    raw_artifacts = _sequence(envelope.get("artifacts"), "run envelope artifacts")
    artifacts: dict[str, _ArtifactReference] = {}
    for index, raw_artifact in enumerate(raw_artifacts):
        artifact = _mapping(raw_artifact, f"run envelope artifact {index}")
        artifact_id = _uuid(
            artifact.get("artifact_id"),
            "run envelope artifact identity",
        )
        if artifact_id in artifacts:
            raise EvaluationContractError("run envelope artifact identities must be unique")
        artifact_type = _nonempty_string(
            artifact.get("artifact_type"),
            "run envelope artifact type",
        )
        if artifact.get("digest_algorithm") != "sha256":
            raise EvaluationContractError("run envelope artifact digest must use sha256")
        digest = _sha256(artifact.get("digest"), "run envelope artifact digest")
        size_bytes = _bounded_size(
            artifact.get("size_bytes"),
            "run envelope artifact size",
        )
        artifacts[artifact_id] = _ArtifactReference(
            artifact_type=artifact_type,
            artifact_id=artifact_id,
            digest=digest,
            size_bytes=size_bytes,
        )

    semantic_artifact = artifacts.get(semantic_artifact_id)
    if (
        semantic_artifact is None
        or semantic_artifact.artifact_type != "semantic_artifact"
        or semantic_artifact.digest != semantic_digest
    ):
        raise EvaluationContractError(
            "run semantic digest identity must match its envelope artifact"
        )
    recovery_artifact_id = _uuid(
        verification.get("recovery_manifest_artifact_id"),
        "recovery manifest artifact identity",
    )
    recovery_artifact = artifacts.get(recovery_artifact_id)
    if recovery_artifact is None or recovery_artifact.artifact_type != "recovery_manifest":
        raise EvaluationContractError(
            "completed run must reference its verified recovery manifest artifact"
        )
    return run_id, config_hash, semantic_digest, artifacts


def _validate_observed_status(
    status_record: Mapping[str, object],
    *,
    envelope: Mapping[str, object],
    run_id: str,
    config_hash: str,
    semantic_digest: str,
) -> None:
    if status_record.get("state") != "completed":
        raise EvaluationContractError("observed run state must be completed")
    _require_identity(status_record, "observed status", "run_id", run_id, "run")
    _require_identity(
        status_record,
        "observed status",
        "config_hash",
        config_hash,
        "config",
    )
    _require_identity(
        status_record,
        "observed status",
        "semantic_digest",
        semantic_digest,
        "semantic digest",
    )
    expected_envelope_digest = hashlib.sha256(_canonical_json(envelope)).hexdigest()
    actual_envelope_digest = _sha256(
        status_record.get("run_envelope_digest"),
        "observed run envelope digest",
    )
    if actual_envelope_digest != expected_envelope_digest:
        raise EvaluationContractError(
            "observed run envelope digest does not match the completed envelope"
        )


def _validate_run_records(
    records: Sequence[Mapping[str, object]],
    *,
    run_id: str,
    config_hash: str,
    semantic_digest: str,
    dataset: dict[str, str],
    tier_quadrants: tuple[tuple[str, str], ...],
    artifacts: Mapping[str, _ArtifactReference],
) -> tuple[_EvidenceReference, ...]:
    by_evidence_id: dict[str, _EvidenceReference] = {}
    for record_index, record in enumerate(records):
        label = f"public run record {record_index}"
        _require_identity(record, label, "run_id", run_id, "run")
        _require_identity(record, label, "config_hash", config_hash, "config")
        _require_identity(
            record,
            label,
            "semantic_digest",
            semantic_digest,
            "semantic digest",
        )
        if _dataset_identity(record.get("dataset"), label) != dataset:
            raise EvaluationContractError("public run dataset identity does not match")
        if _scope_identity(record.get("evaluation_scope"), label) != tier_quadrants:
            raise EvaluationContractError("public run evaluation scope identity does not match")

        facts = _sequence(record.get("facts"), f"{label} facts", allow_missing=True)
        for fact_index, raw_fact in enumerate(facts):
            fact = _mapping(raw_fact, f"{label} fact {fact_index}")
            raw_refs = fact.get("evidence_refs")
            implicitly_accepted = fact.get("status") in (None, "accepted")
            if raw_refs is None:
                if implicitly_accepted:
                    raise EvaluationContractError(
                        "accepted public fact must have an entailed evidence reference"
                    )
                continue
            refs = _sequence(raw_refs, f"{label} fact evidence references")
            if implicitly_accepted and not refs:
                raise EvaluationContractError(
                    "accepted public fact must have an entailed evidence reference"
                )
            for ref_index, raw_ref in enumerate(refs):
                reference = _evidence_reference(
                    raw_ref,
                    f"{label} fact {fact_index} evidence reference {ref_index}",
                )
                envelope_artifact = artifacts.get(reference.artifact_id)
                if (
                    envelope_artifact is None
                    or envelope_artifact.artifact_type != "evidence"
                    or envelope_artifact.digest != reference.digest
                    or envelope_artifact.size_bytes != reference.size_bytes
                ):
                    raise EvaluationContractError(
                        "evidence reference does not match the closed envelope artifact"
                    )
                previous = by_evidence_id.get(reference.evidence_id)
                if previous is not None and previous != reference:
                    raise EvaluationContractError(
                        "evidence identity has conflicting content-addressed references"
                    )
                by_evidence_id[reference.evidence_id] = reference
    return tuple(
        sorted(
            by_evidence_id.values(),
            key=lambda item: (item.evidence_id, item.artifact_id, item.relative_path),
        )
    )


def _validate_evaluation_records(
    records: Sequence[Mapping[str, object]],
    *,
    run_id: str,
    config_hash: str,
    semantic_digest: str,
    dataset: dict[str, str],
    tier_quadrants: tuple[tuple[str, str], ...],
    evidence_ids: frozenset[str],
    artifact_ids: frozenset[str],
) -> None:
    observed_metric_scopes: set[tuple[str, str]] = set()
    for record_index, record in enumerate(records):
        label = f"public evaluation record {record_index}"
        _require_identity(record, label, "run_id", run_id, "run")
        _require_identity(record, label, "config_hash", config_hash, "config")
        if "semantic_digest" in record:
            _require_identity(
                record,
                label,
                "semantic_digest",
                semantic_digest,
                "semantic digest",
            )
        if _dataset_identity(record.get("dataset"), label) != dataset:
            raise EvaluationContractError("public evaluation dataset identity does not match")
        if "evaluation_scope" in record and (
            _scope_identity(record.get("evaluation_scope"), label) != tier_quadrants
        ):
            raise EvaluationContractError("public evaluation scope identity does not match")

        metrics = _sequence(record.get("metrics"), f"{label} metrics")
        if not metrics:
            raise EvaluationContractError("public evaluation metrics must not be empty")
        metric_identities: set[tuple[str, str]] = set()
        for metric_index, raw_metric in enumerate(metrics):
            metric = _mapping(raw_metric, f"{label} metric {metric_index}")
            metric_name = _nonempty_string(
                metric.get("metric_name"),
                "public evaluation metric name",
            )
            metric_version = _nonempty_string(
                metric.get("metric_version"),
                "public evaluation metric version",
            )
            metric_identity = (metric_name, metric_version)
            if metric_identity in metric_identities:
                raise EvaluationContractError("public evaluation metric identities must be unique")
            metric_identities.add(metric_identity)

            tier = metric.get("tier")
            quadrant = metric.get("quadrant")
            if not isinstance(tier, str) or tier not in _TIER_ORDER:
                raise EvaluationContractError("public evaluation metric tier is missing or invalid")
            if not isinstance(quadrant, str) or quadrant not in _QUADRANT_ORDER:
                raise EvaluationContractError(
                    "public evaluation metric quadrant is missing or invalid"
                )
            scope = (tier, quadrant)
            if scope not in tier_quadrants:
                raise EvaluationContractError(
                    "public evaluation metric tier and quadrant do not match evaluation identity"
                )
            observed_metric_scopes.add(scope)
            _validate_metric_value(metric.get("value"))

            metric_evidence = _string_references(
                metric.get("evidence_refs"),
                "public evaluation metric evidence references",
            )
            if not set(metric_evidence).issubset(evidence_ids):
                raise EvaluationContractError(
                    "public evaluation metric evidence reference is not closed"
                )
            metric_artifacts = _string_references(
                metric.get("artifact_refs"),
                "public evaluation metric artifact references",
            )
            if not set(metric_artifacts).issubset(artifact_ids):
                raise EvaluationContractError(
                    "public evaluation metric artifact reference is not closed"
                )
    if observed_metric_scopes != set(tier_quadrants):
        raise EvaluationContractError(
            "public evaluation metrics do not cover the exact declared tier and quadrant identity"
        )


def _validate_metric_value(raw_value: object) -> None:
    value = _mapping(raw_value, "public evaluation metric value")
    kind = value.get("kind")
    if kind == "number":
        _finite_number(value.get("value"), "public evaluation metric number")
        return
    if kind == "series":
        points = _sequence(value.get("points"), "public evaluation metric series")
        if not points:
            raise EvaluationContractError("public evaluation metric series must not be empty")
        for raw_point in points:
            point = _mapping(raw_point, "public evaluation metric series point")
            _nonempty_string(point.get("period"), "public evaluation metric period")
            _finite_number(point.get("value"), "public evaluation metric series number")
        return
    if kind == "boolean":
        if not isinstance(value.get("value"), bool):
            raise EvaluationContractError("public evaluation metric boolean is invalid")
        return
    if kind == "text":
        _nonempty_string(value.get("value"), "public evaluation metric text")
        return
    if kind == "unavailable":
        _nonempty_string(value.get("reason"), "public evaluation metric unavailable reason")
        return
    raise EvaluationContractError("public evaluation metric value kind is invalid")


def _load_retained_evidence(
    root_value: str | os.PathLike[str],
    references: Sequence[_EvidenceReference],
) -> list[dict[str, object]]:
    root = Path(root_value)
    _validate_retained_root(root)
    retained: list[dict[str, object]] = []
    total_size = 0
    for reference in references:
        total_size += reference.size_bytes
        if total_size > _MAX_RETAINED_EVIDENCE_BYTES:
            raise EvaluationContractError(
                "retained evidence aggregate size exceeds the bounded limit"
            )
        raw_content = _read_retained_file(root, reference)
        if hashlib.sha256(raw_content).hexdigest() != reference.digest:
            raise EvaluationContractError(
                "retained evidence digest does not match its closed reference"
            )
        content = _decode_evidence(raw_content, reference)
        retained.append(
            {
                "evidence_id": reference.evidence_id,
                "artifact_id": reference.artifact_id,
                "relative_path": reference.relative_path,
                "digest_algorithm": "sha256",
                "digest": reference.digest,
                "size_bytes": reference.size_bytes,
                "content": _sanitize(content),
            }
        )
    return retained


def _validate_retained_root(root: Path) -> None:
    try:
        root_stat = root.lstat()
    except OSError as exc:
        raise EvaluationContractError("retained evidence root does not exist") from exc
    if stat.S_ISLNK(root_stat.st_mode):
        raise EvaluationContractError("retained evidence root must not be a symlink")
    if not stat.S_ISDIR(root_stat.st_mode):
        raise EvaluationContractError("retained evidence root must be a directory")


def _read_retained_file(root: Path, reference: _EvidenceReference) -> bytes:
    relative = PurePath(reference.relative_path)
    if (
        relative.is_absolute()
        or not relative.parts
        or any(part in ("", ".", "..") for part in relative.parts)
        or "\\" in reference.relative_path
        or "\x00" in reference.relative_path
    ):
        raise EvaluationContractError("evidence path escapes the retained root")
    candidate = root.joinpath(*relative.parts)
    current = root
    try:
        for part in relative.parts:
            current = current / part
            current_stat = current.lstat()
            if stat.S_ISLNK(current_stat.st_mode):
                raise EvaluationContractError("symlinked retained evidence is prohibited")
    except EvaluationContractError:
        raise
    except OSError as exc:
        raise EvaluationContractError(
            "retained evidence reference is missing from the closed set"
        ) from exc

    try:
        resolved_root = root.resolve(strict=True)
        resolved_candidate = candidate.resolve(strict=True)
    except OSError as exc:
        raise EvaluationContractError(
            "retained evidence reference is missing from the closed set"
        ) from exc
    if not resolved_candidate.is_relative_to(resolved_root):
        raise EvaluationContractError("evidence path escapes the retained root")

    try:
        candidate_stat = candidate.stat(follow_symlinks=False)
    except OSError as exc:
        raise EvaluationContractError("retained evidence is not readable") from exc
    if not stat.S_ISREG(candidate_stat.st_mode):
        raise EvaluationContractError("retained evidence must be a regular file")
    if candidate_stat.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
        raise EvaluationContractError(
            "retained evidence is mutable or writable; immutable content is required"
        )
    if candidate_stat.st_size != reference.size_bytes:
        raise EvaluationContractError("retained evidence size does not match its closed reference")
    if candidate_stat.st_size > _MAX_RETAINED_EVIDENCE_BYTES:
        raise EvaluationContractError("retained evidence size exceeds the bounded limit")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = -1
    try:
        descriptor = os.open(candidate, flags)
        opened_stat = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened_stat.st_mode)
            or opened_stat.st_dev != candidate_stat.st_dev
            or opened_stat.st_ino != candidate_stat.st_ino
            or opened_stat.st_size != reference.size_bytes
            or opened_stat.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
        ):
            raise EvaluationContractError(
                "retained evidence changed while its closed reference was verified"
            )
        with os.fdopen(descriptor, "rb", closefd=True) as stream:
            descriptor = -1
            content = stream.read(reference.size_bytes + 1)
    except EvaluationContractError:
        raise
    except OSError as exc:
        raise EvaluationContractError("retained evidence could not be read safely") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if len(content) != reference.size_bytes:
        raise EvaluationContractError("retained evidence size changed while it was read")
    return content


def _decode_evidence(
    raw_content: bytes,
    reference: _EvidenceReference,
) -> Mapping[str, object]:
    try:
        decoded: object = json.loads(
            raw_content.decode("utf-8", errors="strict"),
            parse_constant=lambda value: _reject_json_constant(value),
        )
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise EvaluationContractError("retained evidence must be one valid JSON object") from None
    content = _mapping(decoded, "retained evidence content")
    if content.get("evidence_id") != reference.evidence_id:
        raise EvaluationContractError(
            "retained evidence identity does not match its closed reference"
        )
    for timestamp in ("published_at", "effective_at", "fetched_at", "recorded_at"):
        _nonempty_string(content.get(timestamp), f"retained evidence {timestamp}")

    document = _mapping(content.get("document"), "retained evidence document")
    document_content = _nonempty_string(
        document.get("content"),
        "retained evidence document content",
    )
    document_digest = _sha256(
        document.get("content_sha256"),
        "retained evidence document digest",
    )
    if hashlib.sha256(document_content.encode("utf-8")).hexdigest() != document_digest:
        raise EvaluationContractError(
            "retained evidence document digest does not match its content"
        )
    span = _mapping(content.get("span"), "retained evidence span")
    start = _integer(span.get("start"), "retained evidence span start")
    end = _integer(span.get("end"), "retained evidence span end")
    if start < 0 or end <= start or end > len(document_content):
        raise EvaluationContractError("retained evidence span bounds are invalid")
    span_text = _nonempty_string(span.get("text"), "retained evidence span text")
    if span_text != document_content[start:end]:
        raise EvaluationContractError(
            "retained evidence span does not resolve into the retained document"
        )
    if span.get("verdict") != "entailed":
        raise EvaluationContractError("accepted fact evidence span must be entailed")
    return content


def _evidence_reference(raw: object, label: str) -> _EvidenceReference:
    value = _mapping(raw, label)
    evidence_id = _nonempty_string(value.get("evidence_id"), f"{label} identity")
    artifact_id = _uuid(value.get("artifact_id"), f"{label} artifact identity")
    relative_path = _nonempty_string(value.get("relative_path"), f"{label} path")
    if value.get("digest_algorithm") != "sha256":
        raise EvaluationContractError("evidence reference digest must use sha256")
    digest = _sha256(value.get("digest"), f"{label} digest")
    size_bytes = _bounded_size(value.get("size_bytes"), f"{label} size")
    return _EvidenceReference(
        evidence_id=evidence_id,
        artifact_id=artifact_id,
        relative_path=relative_path,
        digest=digest,
        size_bytes=size_bytes,
    )


def _dataset_identity(value: object, label: str) -> dict[str, str]:
    dataset = _mapping(value, f"{label} dataset identity")
    if set(dataset) != {"dataset_id", "dataset_version"}:
        raise EvaluationContractError(f"{label} dataset identity has unexpected fields")
    return {
        "dataset_id": _nonempty_string(
            dataset.get("dataset_id"),
            f"{label} dataset identity",
        ),
        "dataset_version": _nonempty_string(
            dataset.get("dataset_version"),
            f"{label} dataset identity",
        ),
    }


def _scope_identity(value: object, label: str) -> tuple[tuple[str, str], ...]:
    raw_scope = _sequence(value, label)
    if not raw_scope:
        raise EvaluationContractError(f"{label} must not be empty")
    scope: set[tuple[str, str]] = set()
    for index, raw_item in enumerate(raw_scope):
        item = _mapping(raw_item, f"{label} item {index}")
        tier = item.get("tier")
        quadrant = item.get("quadrant")
        if not isinstance(tier, str) or tier not in _TIER_ORDER:
            raise EvaluationContractError(f"{label} tier is missing or invalid")
        if not isinstance(quadrant, str) or quadrant not in _QUADRANT_ORDER:
            raise EvaluationContractError(f"{label} quadrant is missing or invalid")
        pair = (tier, quadrant)
        if pair in scope:
            raise EvaluationContractError(f"{label} entries must be unique")
        scope.add(pair)
    return tuple(
        sorted(
            scope,
            key=lambda pair: (_TIER_ORDER[pair[0]], _QUADRANT_ORDER[pair[1]]),
        )
    )


def _string_references(value: object, label: str) -> tuple[str, ...]:
    raw_references = _sequence(value, label)
    references = tuple(_nonempty_string(item, label) for item in raw_references)
    if len(set(references)) != len(references):
        raise EvaluationContractError(f"{label} must be unique")
    return references


def _require_identity(
    record: Mapping[str, object],
    label: str,
    field: str,
    expected: str,
    identity_label: str,
) -> None:
    if record.get(field) != expected:
        raise EvaluationContractError(f"{label} {identity_label} identity does not match")


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise EvaluationContractError(f"{label} must be an object")
    return value


def _mapping_sequence(
    value: object,
    label: str,
) -> tuple[Mapping[str, object], ...]:
    sequence = _sequence(value, label)
    if not sequence:
        raise EvaluationContractError(f"{label} must not be empty")
    return tuple(_mapping(item, f"{label} item") for item in sequence)


def _sequence(
    value: object,
    label: str,
    *,
    allow_missing: bool = False,
) -> Sequence[object]:
    if allow_missing and value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise EvaluationContractError(f"{label} must be an array")
    if len(value) > _MAX_COLLECTION_ITEMS:
        raise EvaluationContractError(f"{label} exceeds the bounded item limit")
    return value


def _nonempty_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvaluationContractError(f"{label} must be a non-empty string")
    return value


def _sha256(value: object, label: str) -> str:
    digest = _nonempty_string(value, label)
    if len(digest) != _SHA256_LENGTH or any(
        character not in "0123456789abcdef" for character in digest
    ):
        raise EvaluationContractError(f"{label} must be a lowercase sha256 digest")
    return digest


def _uuid(value: object, label: str) -> str:
    identifier = _nonempty_string(value, label)
    try:
        parsed = UUID(identifier)
    except ValueError:
        raise EvaluationContractError(f"{label} must be a canonical UUID") from None
    if str(parsed) != identifier:
        raise EvaluationContractError(f"{label} must be a canonical UUID")
    return identifier


def _integer(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise EvaluationContractError(f"{label} must be an integer")
    return value


def _bounded_size(value: object, label: str) -> int:
    size = _integer(value, label)
    if size < 0:
        raise EvaluationContractError(f"{label} must be non-negative")
    if size > _MAX_RETAINED_EVIDENCE_BYTES:
        raise EvaluationContractError(f"{label} exceeds the bounded size limit")
    return size


def _finite_number(value: object, label: str) -> float:
    if (
        not isinstance(value, int | float)
        or isinstance(value, bool)
        or not math.isfinite(float(value))
    ):
        raise EvaluationContractError(f"{label} must be a finite number")
    return float(value)


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise EvaluationContractError("MIL-1 artifact values must be finite valid JSON") from exc


def _sanitize(value: object, active: frozenset[int] = frozenset()) -> object:
    if isinstance(value, Mapping):
        identity = id(value)
        if identity in active:
            raise EvaluationContractError("MIL-1 artifact values must not contain cycles")
        nested_active = active | {identity}
        sanitized: dict[str, object] = {}
        for key, nested in value.items():
            if not isinstance(key, str):
                raise EvaluationContractError("MIL-1 artifact object keys must be strings")
            if _is_prohibited_key(key):
                continue
            sanitized[key] = _sanitize(nested, nested_active)
        return sanitized
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        identity = id(value)
        if identity in active:
            raise EvaluationContractError("MIL-1 artifact values must not contain cycles")
        nested_active = active | {identity}
        return [_sanitize(item, nested_active) for item in value]
    return value


def _is_prohibited_key(key: str) -> bool:
    normalized = "_".join(
        part
        for part in "".join(
            character.casefold() if character.isalnum() else "_" for character in key
        ).split("_")
        if part
    )
    collapsed = normalized.replace("_", "")
    if normalized in _PROHIBITED_EXACT_KEYS or collapsed in _PROHIBITED_COLLAPSED_KEYS:
        return True
    parts = frozenset(normalized.split("_"))
    if parts.intersection(
        {"authorization", "cookie", "credential", "gold", "password", "sealed", "secret"}
    ):
        return True
    return collapsed.startswith(("gold", "sealed")) or collapsed.endswith(
        ("apikey", "authorization", "cookie", "credential", "password", "secret", "token")
    )


def _reject_json_constant(value: str) -> object:
    raise EvaluationContractError(f"retained evidence contains non-finite JSON constant {value}")


def _output_destination(value: str | os.PathLike[str]) -> Path:
    try:
        destination = Path(value)
    except TypeError as exc:
        raise EvaluationContractError("output path must be a filesystem path") from exc
    if not destination.name or "\x00" in os.fspath(destination):
        raise EvaluationContractError("output path is invalid")
    if any(part == ".." for part in destination.parts):
        raise EvaluationContractError("output path escape is prohibited")
    return destination


def _publish_atomic(destination: Path, content: bytes) -> None:
    parent = destination.parent
    _reject_symlinked_existing_path(parent, "output parent")
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EvaluationContractError("output parent could not be created") from exc
    _reject_symlinked_existing_path(parent, "output parent")
    try:
        destination_stat = destination.lstat()
    except FileNotFoundError:
        destination_stat = None
    except OSError as exc:
        raise EvaluationContractError("output path could not be inspected") from exc
    if destination_stat is not None:
        if stat.S_ISLNK(destination_stat.st_mode):
            raise EvaluationContractError("output path must not be a symlink")
        if not stat.S_ISREG(destination_stat.st_mode):
            raise EvaluationContractError("output path must name a regular file")

    descriptor = -1
    temporary_name: str | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=parent,
        )
        os.fchmod(descriptor, 0o644)
        with os.fdopen(descriptor, "wb", closefd=True) as stream:
            descriptor = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if destination.is_symlink():
            raise EvaluationContractError("output path became a symlink before publication")
        os.replace(temporary_name, destination)
        temporary_name = None
    except EvaluationContractError:
        raise
    except OSError as exc:
        raise EvaluationContractError("MIL-1 artifact could not be published atomically") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary_name is not None:
            try:
                Path(temporary_name).unlink(missing_ok=True)
            except OSError:
                pass


def _reject_symlinked_existing_path(path: Path, label: str) -> None:
    current = path
    while True:
        try:
            current_stat = current.lstat()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise EvaluationContractError(f"{label} could not be inspected") from exc
        else:
            if stat.S_ISLNK(current_stat.st_mode):
                raise EvaluationContractError(f"{label} must not contain a symlink")
        if current == current.parent:
            break
        current = current.parent
