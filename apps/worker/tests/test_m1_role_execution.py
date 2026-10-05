"""ARC-003 deployed role execution through the real bounded worker runtime.

The worker composition root is exercised with owner-package port fakes.  The
runtime itself, the production runner selected for each fixed role, and the
filesystem artifact mailbox remain real.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast
from uuid import UUID

import pytest

_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_RUN_ID = UUID("00000000-0000-0000-0000-000000000101")
_TASK_ID = UUID("00000000-0000-0000-0000-000000000102")
_ENTITY_ID = UUID("00000000-0000-0000-0000-000000000103")
_CLAIMSET_ID = UUID("00000000-0000-0000-0000-000000000104")
_RECORDED_AT = datetime(2026, 9, 8, 7, 30, tzinfo=UTC)
_VALID_CLAIMSET_BYTES = (
    b'{"as_of":"2026-09-08","claims":[],"claimset_id":'
    b'"00000000-0000-0000-0000-000000000104","document_versions":[],"evidence":[],'
    b'"producer_config_hash":"2222222222222222222222222222222222222222222222222222222222222222",'
    b'"producer_id":"extractor","run_id":"00000000-0000-0000-0000-000000000101"}'
)


class _Contract(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


class _ContractFactory(Protocol):
    def model_validate(self, value: Mapping[str, object]) -> _Contract: ...


class _ArtifactReference(Protocol):
    artifact_id: str
    message_type: str


class _Mailbox(Protocol):
    def publish(
        self,
        *,
        message_type: str,
        payload: bytes,
        producer_id: str,
        target_actor: str,
        entity_id: str,
        ordering_key: str,
    ) -> _ArtifactReference: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


class _RuntimeConfig(Protocol):
    role: str


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _ComposedRuntime(Protocol):
    ports: Mapping[str, object]


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory

    def build_production_ports(self, config: _RuntimeConfig) -> Mapping[str, object]: ...

    def compose_runtime(
        self,
        config: _RuntimeConfig,
        ports: Mapping[str, object],
    ) -> _ComposedRuntime: ...

    def run_once(self, runtime: _ComposedRuntime) -> Mapping[str, object] | None: ...


class _ModelResponseFactory(Protocol):
    def __call__(
        self,
        *,
        role: str,
        provider: str,
        model: str,
        version: str,
        config_hash: str,
        output: Mapping[str, object],
        metadata: Mapping[str, object],
        tokens_in: int,
        tokens_out: int,
        cost_usd: float,
        latency_ms: float,
    ) -> object: ...


class _SignedReferenceFactory(Protocol):
    def __call__(self, artifact_address: str) -> object: ...


class _VerifiedClaimSetFactory(Protocol):
    def __call__(
        self,
        *,
        payload: dict[str, object],
        signature_verified: bool,
        payload_digest_verified: bool,
        semantic_digest_verified: bool,
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class _OutboxRecord:
    position: int
    aggregate_type: str
    aggregate_id: UUID
    event_type: str
    payload: Mapping[str, object]
    recorded_at: datetime
    projected_at: datetime | None


def _module(name: str) -> ModuleType:
    return import_module(name)


def _runtime_surface() -> _RuntimeSurface:
    return cast(_RuntimeSurface, _module("nodetrust_worker.runtime"))


def _contract(name: str, value: Mapping[str, object]) -> _Contract:
    factory = cast(
        _ContractFactory,
        getattr(_module("nodetrust_contracts"), name),
    )
    return factory.model_validate(value)


def _canonicalize(value: Mapping[str, object]) -> bytes:
    operation = cast(
        Callable[[object], bytes],
        getattr(_module("nodetrust_orchestration"), "canonicalize_rfc8785"),
    )
    return operation(value)


def _signed_reference(address: str) -> object:
    factory = cast(
        _SignedReferenceFactory,
        getattr(_module("nodetrust_orchestration"), "SignedClaimSetReference"),
    )
    return factory(address)


class _PlannerDatabaseFake:
    def __init__(self) -> None:
        self.run_status_reads: list[int] = []
        self.claim_status_reads: list[int] = []

    def probe(self) -> None:
        return None

    def read_run_status(self, *, limit: int) -> tuple[Mapping[str, object], ...]:
        self.run_status_reads.append(limit)
        return (
            {
                "entity_id": str(_ENTITY_ID),
                "run_id": str(_RUN_ID),
                "state": "partial",
                "open_questions": ["Confirm the current legal name from a primary source."],
            },
        )

    def read_claim_status(self, *, limit: int) -> tuple[Mapping[str, object], ...]:
        self.claim_status_reads.append(limit)
        return (
            {
                "entity_id": str(_ENTITY_ID),
                "predicate": "LEGAL_NAME",
                "freshness_state": "overdue",
            },
        )


class _ProjectorDatabaseFake:
    def __init__(self, records: Sequence[_OutboxRecord]) -> None:
        self.records = tuple(records)
        self.read_positions: list[int] = []
        self.acknowledged: list[int] = []

    def probe(self) -> None:
        return None

    def read_outbox(self, *, after_event_id: int, limit: int) -> tuple[_OutboxRecord, ...]:
        self.read_positions.append(after_event_id)
        return tuple(record for record in self.records if record.position > after_event_id)[:limit]

    def mark_projected(self, event_id: int) -> None:
        self.acknowledged.append(event_id)


class _CommitterDatabaseFake:
    def __init__(self) -> None:
        self.committed: list[object] = []

    def probe(self) -> None:
        return None

    def commit_claimset(self, commit_batch: object) -> Mapping[str, object]:
        self.committed.append(commit_batch)
        return {"state": "committed", "fact_ids": []}

    def record_follow_up(self, decision: object, task: object) -> Mapping[str, object]:
        return {"decision": decision, "task": task}

    def resolve_entity(
        self,
        left_id: object,
        right_id: object,
        decision: object,
    ) -> Mapping[str, object]:
        return {"left_id": left_id, "right_id": right_id, "decision": decision}

    def retire_fact(self, fact_id: object, evidence: object) -> Mapping[str, object]:
        return {"fact_id": fact_id, "evidence": evidence}


class _ModelPortFake:
    def __init__(self, outputs: Sequence[Mapping[str, object]]) -> None:
        self._outputs = list(outputs)
        self.calls: list[str] = []

    def probe(self) -> None:
        return None

    def complete(
        self,
        *,
        role: str,
        prompt: str,
        schema: type[object],
    ) -> object:
        del prompt, schema
        self.calls.append(role)
        output = self._outputs.pop(0)
        response = cast(
            _ModelResponseFactory,
            getattr(_module("nodetrust_models"), "ModelResponseRecord"),
        )
        return response(
            role=role,
            provider="test-provider",
            model="test-model",
            version="2026-09-08",
            config_hash="1" * 64,
            output=output,
            metadata={},
            tokens_in=1,
            tokens_out=1,
            cost_usd=0.01,
            latency_ms=1.0,
        )


class _SourceFake:
    def __init__(self, evidence_pack: _Contract) -> None:
        self.evidence_pack = evidence_pack
        self.requests: list[Mapping[str, object]] = []

    def probe(self) -> None:
        return None

    def fetch(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.requests.append(request)
        return cast(Mapping[str, object], self.evidence_pack.model_dump(mode="json"))


class _SignerFake:
    def __init__(self) -> None:
        self.payloads: list[Mapping[str, object]] = []

    def probe(self) -> None:
        return None

    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> object:
        assert recorded_from
        self.payloads.append(payload)
        return _signed_reference("sha256:" + "a" * 64)

    def publish(
        self,
        *,
        protected: Mapping[str, object],
        payload: bytes,
        entity_id: str,
        ordering_key: str,
    ) -> object:
        del protected, payload, entity_id, ordering_key
        return self.sign({}, recorded_from=_RECORDED_AT.isoformat())


class _VerifierFake:
    def __init__(self, *, reject: bool = False) -> None:
        self.reject = reject
        self.addresses: list[str] = []

    def verify(self, artifact_address: str) -> object:
        self.addresses.append(artifact_address)
        if self.reject:
            error_type = cast(
                type[Exception],
                getattr(_module("nodetrust_orchestration"), "VerificationError"),
            )
            raise error_type("claimset-signature-invalid")
        verified = cast(
            _VerifiedClaimSetFactory,
            getattr(_module("nodetrust_orchestration"), "VerifiedClaimSet"),
        )
        return verified(
            payload=_claimset_payload().model_dump(mode="json"),
            signature_verified=True,
            payload_digest_verified=True,
            semantic_digest_verified=True,
        )


class _GraphRuntimeFake:
    def __init__(self, outbox: object) -> None:
        self.outbox = outbox
        self.applied_positions: list[int] = []

    def probe(self) -> None:
        return None

    def apply_available(self) -> int:
        reader = cast(_OutboxReader, self.outbox)
        records = reader.read_after(0)
        for record in records:
            self.applied_positions.append(record.position)
            reader.acknowledge(record.position)
        return len(records)

    def apply(self, event: object) -> None:
        record = cast(_OutboxRecord, event)
        self.applied_positions.append(record.position)

    def rebuild_from_event_zero(self) -> int:
        return self.apply_available()

    def close(self) -> None:
        return None


class _OutboxReader:
    def read_after(self, event_id: int) -> Sequence[_OutboxRecord]:
        raise NotImplementedError

    def acknowledge(self, position: int) -> None:
        raise NotImplementedError


class _ProbeOnly:
    def probe(self) -> None:
        return None


def test_arc_003_planner_reads_postgres_views_and_only_publishes_to_researcher(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _research_task()
    planner_database = _PlannerDatabaseFake()
    planning_model = _ModelPortFake(
        [cast(Mapping[str, object], task.model_dump(mode="json"))]
    )
    config = _runtime_config("planner", tmp_path)
    runtime = _production_runtime(
        config,
        monkeypatch,
        planner_database=planner_database,
        model=planning_model,
    )

    result = _run_once_or_fail(runtime)

    assert result is not None, "ARC-003 Planner must execute one PostgreSQL-driven plan step"
    assert result.get("actor") == "planner"
    assert result.get("state") == "processed"
    assert planner_database.run_status_reads
    assert planner_database.claim_status_reads
    assert planning_model.calls == ["planner"]
    researcher_mailbox = _mailbox(tmp_path, capability="research-worker")
    owner_id = "planner-output-observer"
    task_lease = researcher_mailbox.claim_next(
        target_actor="researcher",
        owner_id=owner_id,
    )
    assert task_lease is not None
    assert getattr(task_lease, "message_type") == "ResearchTask"
    researcher_mailbox.release(task_lease, owner_id=owner_id)
    with pytest.raises(getattr(_module("nodetrust_orchestration"), "MailboxError")):
        cast(_Mailbox, runtime.ports["mailbox"]).claim_next(
            target_actor="researcher",
            owner_id="planner-must-not-consume",
        )


def test_arc_003_research_worker_services_researcher_then_extractor_without_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mailbox = _mailbox(tmp_path, capability="planner")
    task = _research_task()
    evidence = _evidence_pack()
    claimset = _claimset_payload()
    mailbox.publish(
        message_type="ResearchTask",
        payload=_contract_bytes(task),
        producer_id="planner",
        target_actor="researcher",
        entity_id=str(_ENTITY_ID),
        ordering_key="001-research",
    )
    source = _SourceFake(evidence)
    extraction_model = _ModelPortFake(
        [cast(Mapping[str, object], claimset.model_dump(mode="json"))]
    )
    config = _runtime_config("research-worker", tmp_path)
    runtime = _production_runtime(
        config,
        monkeypatch,
        source=source,
        model=extraction_model,
    )

    researcher_result = _run_once_or_fail(runtime)
    extractor_result = _run_once_or_fail(runtime)

    assert researcher_result is not None
    assert researcher_result.get("actor") == "researcher"
    assert researcher_result.get("output_message_type") == "EvidencePack"
    assert extractor_result is not None
    assert extractor_result.get("actor") == "extractor"
    assert extractor_result.get("output_message_type") == "ClaimSetPayload"
    assert source.requests
    assert extraction_model.calls == ["extractor"]
    assert "database_url" not in runtime.ports
    assert "planner_database" not in runtime.ports
    assert "committer_database" not in runtime.ports
    signer_mailbox = _mailbox(tmp_path, capability="claimset-signer")
    owner_id = "signer-input-observer"
    signed_input = signer_mailbox.claim_next(
        target_actor="claimset-signer",
        owner_id=owner_id,
    )
    assert signed_input is not None
    assert getattr(signed_input, "message_type") == "ClaimSetPayload"
    signer_mailbox.release(signed_input, owner_id=owner_id)


def test_arc_003_signer_consumes_only_claimset_payload_and_publishes_committer_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ed25519_signing_key: Path,
) -> None:
    mailbox = _mailbox(tmp_path, capability="research-worker")
    mailbox.publish(
        message_type="ClaimSetPayload",
        payload=_contract_bytes(_claimset_payload()),
        producer_id="extractor",
        target_actor="claimset-signer",
        entity_id=str(_ENTITY_ID),
        ordering_key="002-sign",
    )
    signer = _SignerFake()
    config = _runtime_config(
        "claimset-signer",
        tmp_path,
        signing_key=ed25519_signing_key,
    )
    runtime = _production_runtime(config, monkeypatch, signer=signer)

    result = _run_once_or_fail(runtime)

    assert result is not None
    assert result.get("actor") == "claimset-signer"
    assert result.get("input_message_type") == "ClaimSetPayload"
    assert result.get("output_message_type") == "SignedClaimSetReference"
    assert signer.payloads
    committer_mailbox = _mailbox(tmp_path, capability="committer")
    owner_id = "committer-input-observer"
    reference = committer_mailbox.claim_next(
        target_actor="committer",
        owner_id=owner_id,
    )
    assert reference is not None
    assert getattr(reference, "message_type") == "SignedClaimSetReference"
    committer_mailbox.release(reference, owner_id=owner_id)


def test_arc_003_committer_verifies_reference_before_security_definer_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mailbox = _mailbox(tmp_path, capability="claimset-signer")
    mailbox.publish(
        message_type="SignedClaimSetReference",
        payload=_canonicalize({"artifact_address": "sha256:" + "a" * 64}),
        producer_id="claimset-signer",
        target_actor="committer",
        entity_id=str(_ENTITY_ID),
        ordering_key="003-commit",
    )
    verifier = _VerifierFake()
    committer_database = _CommitterDatabaseFake()
    config = _runtime_config("committer", tmp_path)
    runtime = _production_runtime(
        config,
        monkeypatch,
        committer_database=committer_database,
        model=_ModelPortFake([]),
        verifier=verifier,
    )

    result = _run_once_or_fail(runtime)

    assert result is not None
    assert result.get("actor") == "committer"
    assert result.get("input_message_type") == "SignedClaimSetReference"
    assert result.get("state") == "processed"
    assert verifier.addresses == ["sha256:" + "a" * 64]
    assert len(committer_database.committed) == 1
    assert "source" not in runtime.ports


def test_arc_003_projector_drains_ordered_postgres_outbox_without_mailbox_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = (
        _outbox_record(41),
        _outbox_record(42),
    )
    projector_database = _ProjectorDatabaseFake(records)
    graph_runtime = _GraphRuntimeFake(_ProbeOnly())
    config = _runtime_config("projector", tmp_path)
    runtime = _production_runtime(
        config,
        monkeypatch,
        projector_database=projector_database,
        graph_runtime=graph_runtime,
    )

    result = _run_once_or_fail(runtime)

    assert result is not None
    assert result.get("actor") == "projector"
    assert result.get("state") == "processed"
    assert result.get("projected_count") == 2
    assert projector_database.read_positions == [0]
    assert projector_database.acknowledged == [41, 42]
    assert graph_runtime.applied_positions == [41, 42]
    assert "mailbox" not in runtime.ports


def test_arc_010_cross_role_input_is_unrepresentable_at_the_publisher_capability(
    tmp_path: Path,
) -> None:
    planner_mailbox = _mailbox(tmp_path, capability="planner")
    mailbox_error = getattr(_module("nodetrust_orchestration"), "MailboxError")

    with pytest.raises(mailbox_error):
        planner_mailbox.publish(
            message_type="ResearchTask",
            payload=b"{}",
            producer_id="planner",
            target_actor="claimset-signer",
            entity_id=str(_ENTITY_ID),
            ordering_key="004-cross-role",
        )


@pytest.mark.parametrize(
    ("payload", "corrupt_digest", "failure_code"),
    (
        (b"{malformed", False, "input-contract-invalid"),
        (
            _VALID_CLAIMSET_BYTES,
            True,
            "leased-input-unreadable",
        ),
    ),
    ids=("malformed", "digest-invalid"),
)
def test_arc_003_invalid_signer_inputs_are_released_without_capability_collapse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ed25519_signing_key: Path,
    payload: bytes,
    corrupt_digest: bool,
    failure_code: str,
) -> None:
    mailbox = _mailbox(tmp_path, capability="research-worker")
    reference = mailbox.publish(
        message_type="ClaimSetPayload",
        payload=payload,
        producer_id="extractor",
        target_actor="claimset-signer",
        entity_id=str(_ENTITY_ID),
        ordering_key="004-invalid",
    )
    if corrupt_digest:
        _replace_content_bytes(
            tmp_path / "mailbox" / "unsigned-claimset",
            payload,
            payload + b"tampered",
        )
    signer = _SignerFake()
    runtime = _production_runtime(
        _runtime_config(
            "claimset-signer",
            tmp_path,
            signing_key=ed25519_signing_key,
        ),
        monkeypatch,
        signer=signer,
    )

    result = _run_once_or_fail(runtime)

    assert result is not None
    assert result.get("state") == "partial"
    assert failure_code in cast(Sequence[str], result.get("failure_codes", ()))
    _assert_released_input(
        _mailbox(tmp_path, capability="claimset-signer"),
        reference,
        target_actor="claimset-signer",
    )
    assert signer.payloads == []
    assert frozenset(runtime.ports) == frozenset(
        {"mailbox", "checkpoint_store", "runner", "signer"}
    )


def test_arc_003_signature_invalid_reference_is_released_before_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mailbox = _mailbox(tmp_path, capability="claimset-signer")
    reference = mailbox.publish(
        message_type="SignedClaimSetReference",
        payload=_canonicalize({"artifact_address": "sha256:" + "b" * 64}),
        producer_id="claimset-signer",
        target_actor="committer",
        entity_id=str(_ENTITY_ID),
        ordering_key="005-invalid-signature",
    )
    verifier = _VerifierFake(reject=True)
    committer_database = _CommitterDatabaseFake()
    runtime = _production_runtime(
        _runtime_config("committer", tmp_path),
        monkeypatch,
        committer_database=committer_database,
        model=_ModelPortFake([]),
        verifier=verifier,
    )

    result = _run_once_or_fail(runtime)

    assert result is not None
    assert result.get("state") == "partial"
    assert "claimset-verification-failed" in cast(
        Sequence[str], result.get("failure_codes", ())
    )
    _assert_released_input(
        _mailbox(tmp_path, capability="committer"),
        reference,
        target_actor="committer",
    )
    assert committer_database.committed == []
    assert "source" not in runtime.ports


def _production_runtime(
    config: _RuntimeConfig,
    monkeypatch: pytest.MonkeyPatch,
    *,
    planner_database: _PlannerDatabaseFake | None = None,
    projector_database: _ProjectorDatabaseFake | None = None,
    committer_database: _CommitterDatabaseFake | None = None,
    source: _SourceFake | None = None,
    model: _ModelPortFake | None = None,
    signer: _SignerFake | None = None,
    verifier: _VerifierFake | None = None,
    graph_runtime: _GraphRuntimeFake | None = None,
) -> _ComposedRuntime:
    storage_module = _module("nodetrust_storage")
    sources_module = _module("nodetrust_sources")
    models_module = _module("nodetrust_models")
    orchestration_module = _module("nodetrust_orchestration")
    graph_module = _module("nodetrust_graph_projection")
    if planner_database is not None:
        monkeypatch.setattr(
            storage_module,
            "create_planner_database_port",
            lambda dsn: planner_database,
        )
    if projector_database is not None:
        monkeypatch.setattr(
            storage_module,
            "create_projector_database_port",
            lambda dsn: projector_database,
        )
    if committer_database is not None:
        monkeypatch.setattr(
            storage_module,
            "create_committer_database_port",
            lambda dsn: committer_database,
        )
    if source is not None:
        monkeypatch.setattr(
            sources_module,
            "create_runtime_source",
            lambda **kwargs: source,
        )
    if model is not None:
        monkeypatch.setattr(
            models_module,
            "ConfiguredModelPort",
            lambda **kwargs: model,
        )
    if signer is not None:
        monkeypatch.setattr(
            orchestration_module,
            "create_claimset_signer",
            lambda **kwargs: signer,
        )
    if verifier is not None:
        monkeypatch.setattr(
            orchestration_module,
            "create_claimset_verifier",
            lambda **kwargs: verifier,
        )
        monkeypatch.setattr(
            orchestration_module,
            "ClaimSetVerifier",
            lambda *args, **kwargs: verifier,
        )
    if graph_runtime is not None:
        def create_graph_runtime(**kwargs: object) -> _GraphRuntimeFake:
            graph_runtime.outbox = kwargs["outbox"]
            return graph_runtime

        monkeypatch.setattr(
            graph_module,
            "create_neo4j_runtime",
            create_graph_runtime,
        )

    runtime_surface = _runtime_surface()
    production_ports = dict(runtime_surface.build_production_ports(config))
    probe_ports: dict[str, object] = dict(production_ports)
    replacements: Mapping[str, object | None] = {
        "planner_database": planner_database,
        "projector_database": projector_database,
        "committer_database": committer_database,
        "source": source,
        "planning_model": model,
        "extraction_model": model,
        "judge_model": model,
        "signer": signer,
        "graph": graph_runtime,
    }
    for name, replacement in replacements.items():
        if name in probe_ports and replacement is not None:
            probe_ports[name] = replacement
    return runtime_surface.compose_runtime(config, probe_ports)


def _runtime_config(
    role: str,
    tmp_path: Path,
    *,
    signing_key: Path | None = None,
) -> _RuntimeConfig:
    mailbox_root = tmp_path / "mailbox"
    environ = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": str(_ENTITY_ID),
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environ.update(_typed_root_environment(mailbox_root, role=role))
    if role == "research-worker":
        retained_blob_root = mailbox_root / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environ["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    role_environment: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": "postgresql://nodetrust_planner@db/nodetrust",
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": (
                "https://planner-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_PLANNER_API_KEY": "planner-api-key-for-t452",
        },
        "research-worker": {
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.internal/v1",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": (
                "https://extractor-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t452",
        },
        "claimset-signer": {
            "NODETRUST_SIGNING_KEY_ID": "claimset-2026-09",
            "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
        },
        "committer": {
            "NODETRUST_COMMITTER_DATABASE_URL": (
                "postgresql://nodetrust_committer@db/nodetrust"
            ),
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": (
                "https://judge-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
        },
        "projector": {
            "NODETRUST_PROJECTOR_DATABASE_URL": (
                "postgresql://nodetrust_projector@db/nodetrust"
            ),
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j.internal:7687",
            "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
            "NODETRUST_GRAPH_PASSWORD": "projection-secret",
        },
    }
    environ.update(role_environment[role])
    return _runtime_surface().RuntimeConfig.from_env(environ)


def _mailbox(tmp_path: Path, *, capability: str) -> _Mailbox:
    orchestration = _module("nodetrust_orchestration")
    route_factory = getattr(orchestration, "ArtifactMailboxRoute")
    mailbox_factory = getattr(orchestration, "create_routed_artifact_mailbox")
    route_contracts = {
        "research-task": ("ResearchTask", "planner", "researcher"),
        "evidence-pack": ("EvidencePack", "researcher", "extractor"),
        "unsigned-claimset": ("ClaimSetPayload", "extractor", "claimset-signer"),
        "signed-claimset": (
            "SignedClaimSetReference",
            "claimset-signer",
            "committer",
        ),
    }
    role_routes: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
        "claimset-signer": ("unsigned-claimset", "signed-claimset"),
        "committer": ("signed-claimset",),
    }
    routes = []
    for route_id in role_routes[capability]:
        route_root = tmp_path / "mailbox" / route_id
        route_root.mkdir(parents=True, exist_ok=True)
        routes.append(
            route_factory(
                message_type=route_contracts[route_id][0],
                producer_id=route_contracts[route_id][1],
                target_actor=route_contracts[route_id][2],
                root=route_root,
            )
        )
    return cast(
        _Mailbox,
        mailbox_factory(
            capability=capability,
            routes=routes,
            max_artifact_bytes=1_000_000,
        ),
    )


def _typed_root_environment(mailbox_root: Path, *, role: str) -> dict[str, str]:
    root_names: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": ("research-task", "evidence-pack", "unsigned-claimset"),
        "claimset-signer": ("unsigned-claimset", "signed-claimset"),
        "committer": ("signed-claimset",),
        "projector": (),
    }
    variables = {
        "research-task": "NODETRUST_RESEARCH_TASK_MAILBOX_ROOT",
        "evidence-pack": "NODETRUST_EVIDENCE_PACK_MAILBOX_ROOT",
        "unsigned-claimset": "NODETRUST_UNSIGNED_CLAIMSET_MAILBOX_ROOT",
        "signed-claimset": "NODETRUST_SIGNED_CLAIMSET_MAILBOX_ROOT",
    }
    configured = {
        variables[root_name]: mailbox_root / root_name
        for root_name in root_names[role]
    }
    configured["NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"] = (
        mailbox_root / "operational-checkpoint"
    )
    for path in configured.values():
        path.mkdir(parents=True, exist_ok=True)
    return {name: str(path) for name, path in configured.items()}


def _assert_released_input(
    mailbox: _Mailbox,
    reference: _ArtifactReference,
    *,
    target_actor: str,
) -> None:
    owner_id = f"{target_actor}-retry-observer"
    lease = mailbox.claim_next(target_actor=target_actor, owner_id=owner_id)
    assert lease is not None
    assert getattr(lease, "artifact_id") == reference.artifact_id
    mailbox.release(lease, owner_id=owner_id)


def _research_task() -> _Contract:
    return _contract(
        "ResearchTask",
        {
            "allowed_sources": ["government-primary"],
            "as_of": "2026-09-08",
            "budget": {
                "max_cost_usd": 1.0,
                "max_tokens_in": 500,
                "max_tokens_out": 250,
                "max_tool_calls": 2,
                "max_wall_seconds": 30,
            },
            "entity_id": str(_ENTITY_ID),
            "predicate_scope": ["LEGAL_NAME"],
            "question": "Confirm the current legal name from a primary government source.",
            "reason": "overdue",
            "run_id": str(_RUN_ID),
            "seed": 7,
            "task_id": str(_TASK_ID),
        },
    )


def _evidence_pack() -> _Contract:
    return _contract(
        "EvidencePack",
        {
            "adapter": "langgraph",
            "adapter_version": "test-v1",
            "budget_report": {
                "cost_usd": 0.01,
                "tokens_in": 10,
                "tokens_out": 5,
                "tool_calls": 1,
                "wall_seconds": 1.0,
            },
            "coverage": {
                "budget_exhausted": False,
                "open_questions": [],
                "sources_checked": ["government-primary"],
                "sources_failed": [],
            },
            "document_version_ids": [],
            "evidence_span_ids": [],
            "task_id": str(_TASK_ID),
            "trace_id": "1" * 32,
        },
    )


def _claimset_payload() -> _Contract:
    return _contract(
        "ClaimSetPayload",
        {
            "as_of": "2026-09-08",
            "claims": [],
            "claimset_id": str(_CLAIMSET_ID),
            "document_versions": [],
            "evidence": [],
            "producer_config_hash": "2" * 64,
            "producer_id": "extractor",
            "run_id": str(_RUN_ID),
        },
    )


def _contract_bytes(contract: _Contract) -> bytes:
    return _canonicalize(contract.model_dump(mode="json"))


def _outbox_record(position: int) -> _OutboxRecord:
    return _OutboxRecord(
        position=position,
        aggregate_type="entity",
        aggregate_id=_ENTITY_ID,
        event_type="fact.accepted",
        payload={"position": position},
        recorded_at=_RECORDED_AT,
        projected_at=None,
    )


def _replace_content_bytes(root: Path, before: bytes, after: bytes) -> None:
    matches = [
        path
        for path in root.rglob("*")
        if path.is_file() and path.read_bytes() == before
    ]
    assert len(matches) == 1, "test setup must identify one immutable content object"
    matches[0].write_bytes(after)


def _run_once_or_fail(runtime: _ComposedRuntime) -> Mapping[str, object] | None:
    try:
        return _runtime_surface().run_once(runtime)
    except RuntimeError as error:
        pytest.fail(
            f"ARC-003 requires a real bounded role step; deployed runner refused it: {error}",
            pytrace=False,
        )
