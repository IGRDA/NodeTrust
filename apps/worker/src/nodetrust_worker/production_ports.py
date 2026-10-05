"""Concrete, lazy production adapters for capability-specific worker processes.

Construction is deliberately side-effect free.  ``compose_runtime`` invokes each
adapter's probe, so missing databases, model endpoints, Sources, and Neo4j fail before
the first bounded worker step without collapsing capabilities into a shared client.
"""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import os
import re
import ssl
import stat
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from copy import deepcopy
from datetime import UTC, date, datetime
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Protocol, cast
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid4, uuid5

from nodetrust_observability import JsonlTraceExporter as _JsonlTraceExporter
from nodetrust_observability import TraceRecorder as _TraceRecorder

from . import trace_instrumentation

type JsonRecord = Mapping[str, object]

_MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
_MAX_SOURCE_BYTES = 1024 * 1024
_MAX_RUN_CONFIG_BYTES = 1024 * 1024
_MAX_PROMPT_BYTES = 128 * 1024
_RESEARCH_SOURCE_ADAPTERS = frozenset({"gleif", "synthetic", "web-fetch"})
_MODEL_ASSIGNMENT_ROLES = frozenset({"planner", "extractor", "judge"})
_REQUIRED_MODEL_ROLES = frozenset(
    {"planner", "researcher", "extractor", "resolver", "judge", "adjudicator"}
)
_SHA256_HEX = re.compile(r"[0-9a-f]{64}\Z")
_SIGNER_FAILURE_CODE_ALIASES: Mapping[str, str] = MappingProxyType(
    {"claimset-payload-invalid": "input-contract-invalid"}
)


class ProductionConfig(Protocol):
    @property
    def role(self) -> str: ...

    @property
    def mailbox_roots(self) -> Mapping[str, Path]: ...

    @property
    def operational_checkpoint_root(self) -> Path: ...

    @property
    def entity_id(self) -> str: ...

    @property
    def as_of(self) -> date: ...

    @property
    def database_url(self) -> str | None: ...

    @property
    def signing_key_path(self) -> Path | None: ...

    @property
    def signing_key_id(self) -> str | None: ...

    @property
    def graph_username(self) -> str | None: ...

    @property
    def graph_password(self) -> str | None: ...

    @property
    def egress_allowlist(self) -> Sequence[str]: ...

    @property
    def endpoint_allowlists(self) -> Mapping[str, tuple[str, ...]]: ...

    @property
    def run_config_path(self) -> Path | None: ...

    @property
    def run_config_hash(self) -> str | None: ...

    @property
    def model_credential(self) -> str | None: ...

    @property
    def runtime_binding_path(self) -> Path | None: ...

    @property
    def source_routes(self) -> Mapping[str, Mapping[str, object]]: ...

    @property
    def world_clock(self) -> Mapping[str, object]: ...

    @property
    def retained_blob_root(self) -> Path | None: ...

    @property
    def trace_export_path(self) -> Path | None: ...

    @property
    def max_source_requests(self) -> int: ...


class _ArtifactMailboxPort(Protocol):
    def publish(self, **kwargs: object) -> object: ...

    def list_ready(self, *, target_actor: str) -> tuple[object, ...]: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def read_payload(self, lease: object, *, owner_id: str) -> bytes: ...

    def complete(self, lease: object, *, owner_id: str) -> None: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


class _BlobStore(Protocol):
    def preserve(self, content_digest: str, content: bytes) -> str: ...


class _ModelDelegate(Protocol):
    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object: ...


class _JudgeDelegate(Protocol):
    provider: str
    model: str
    prompt_version: str

    def judge(
        self,
        *,
        claim: Mapping[str, object],
        proposal: Mapping[str, object],
    ) -> Mapping[str, object]: ...


class _CommitBatchDelegate(Protocol):
    def commit_batch(self, commit_batch: Mapping[str, object]) -> Mapping[str, object]: ...


class _CaptureCommitter(Protocol):
    def commit(self, *, run_id: str, semantic_result: Mapping[str, object]) -> None: ...


class _SourceDelegate(Protocol):
    def fetch(self, request: Mapping[str, object]) -> object: ...


class _RuntimeSource(Protocol):
    def fetch(
        self,
        request: Mapping[str, object],
        world_clock: Mapping[str, object],
    ) -> object: ...


class _RuntimeSourceFactory(Protocol):
    def __call__(self, **configuration: object) -> _RuntimeSource: ...


class _PlannerDatabaseDelegate(Protocol):
    def probe(self) -> None: ...

    def read_claim_status(self, *, limit: int) -> object: ...

    def read_run_status(self, *, limit: int) -> object: ...


class _CommitterDatabaseDelegate(Protocol):
    def probe(self) -> None: ...

    def commit_claimset(self, commit_batch: object) -> object: ...

    def prepare_knowledge_change(self, commit_batch: object) -> object: ...

    def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object: ...

    def commit_gleif_seed(self, records: object) -> object: ...

    def entity_names(self, entity_id: str) -> list[str]: ...

    def fact_state(self, fact_id: str) -> dict[str, object] | None: ...

    def commit_corpus_batch(self, batch: object) -> object: ...

    def record_follow_up(self, decision: object, task: object) -> object: ...

    def resolve_entity(self, left_id: object, right_id: object, decision: object) -> object: ...

    def retire_fact(self, fact_id: object, evidence: object) -> object: ...


class _ProjectorDatabaseDelegate(Protocol):
    def probe(self) -> None: ...

    def read_outbox(self, *, after_event_id: int, limit: int) -> object: ...

    def mark_projected(self, event_id: int) -> None: ...


class _GraphRuntimeDelegate(Protocol):
    def apply_available(self) -> int: ...

    def close(self) -> None: ...

    def rebuild_from_event_zero(self) -> int: ...


class _ClaimSetSignerDelegate(Protocol):
    def sign(self, payload: Mapping[str, object], *, recorded_from: str) -> object: ...


class _ContractValue(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


class _ContractFactory(Protocol):
    def model_validate(self, value: object) -> _ContractValue: ...


class _RoleStepResultPort(Protocol):
    actor: str
    state: str
    input_message_type: str | None
    output_message_type: str | None
    failure_codes: tuple[str, ...]
    next_options: tuple[str, ...]


class _RoleStepPort(Protocol):
    def run_once(self) -> _RoleStepResultPort: ...


class _VerifierDelegate(Protocol):
    def verify(self, artifact_address: str) -> object: ...


class _RuntimeBindableRunner(Protocol):
    def bind_runtime_ports(self, ports: Mapping[str, object]) -> None: ...

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None: ...


class _ArtifactMailboxRouteFactory(Protocol):
    def __call__(
        self,
        *,
        message_type: str,
        producer_id: str,
        target_actor: str,
        root: Path,
    ) -> object: ...


class _ConfiguredModelFactory(Protocol):
    def __call__(
        self,
        *,
        assignments: Sequence[Mapping[str, object]],
        config_hash: str,
        transport: object,
    ) -> _ModelDelegate: ...


class _AuthenticatedProviderAdapterFactory(Protocol):
    def __call__(
        self,
        *,
        assignment: Mapping[str, object],
        endpoint_binding: Mapping[str, object],
        allowed_endpoints: Sequence[str],
        credential: Mapping[str, object] | None,
        config_hash: str,
        transport: object,
    ) -> object: ...


class _RunConfigFactory(Protocol):
    def model_validate(self, value: object) -> object: ...


class _BlobStoreFactory(Protocol):
    def __call__(self, root: Path) -> _BlobStore: ...


class _StorageModule(Protocol):
    def create_planner_database_port(self, dsn: str) -> _PlannerDatabaseDelegate: ...

    def create_committer_database_port(self, dsn: str) -> _CommitterDatabaseDelegate: ...

    def create_projector_database_port(self, dsn: str) -> _ProjectorDatabaseDelegate: ...


class _GraphModule(Protocol):
    def create_neo4j_runtime(
        self,
        *,
        uri: str,
        username: str,
        password: str,
        database: str,
        projection_name: str,
        outbox: object,
    ) -> _GraphRuntimeDelegate: ...


class _OrchestrationModule(Protocol):
    ArtifactMailboxRoute: _ArtifactMailboxRouteFactory

    def create_routed_artifact_mailbox(
        self,
        *,
        capability: str,
        routes: Sequence[object],
        max_artifact_bytes: int,
    ) -> _ArtifactMailboxPort: ...

    def create_claimset_verifier(
        self,
        *,
        artifact_root: Path,
        run_config_path: Path,
        expected_config_hash: str,
    ) -> _VerifierDelegate: ...

    def create_claimset_signer(
        self,
        *,
        key_id: str,
        private_key_path: Path,
        **compatibility: object,
    ) -> _ClaimSetSignerDelegate: ...

    def create_researcher_role_step(
        self,
        mailbox: object,
        research: object,
        *,
        owner_id: str,
    ) -> _RoleStepPort: ...

    def create_extractor_role_step(
        self,
        mailbox: object,
        extractor: object,
        *,
        owner_id: str,
    ) -> _RoleStepPort: ...

    def create_claimset_signer_role_step(
        self,
        mailbox: object,
        signer: object,
        *,
        owner_id: str,
        recorded_from: object,
    ) -> _RoleStepPort: ...

    def create_committer_role_step(
        self,
        mailbox: object,
        verifier: object,
        committer: object,
        *,
        owner_id: str,
    ) -> _RoleStepPort: ...

    def canonicalize_rfc8785(self, value: object) -> bytes: ...


class _ContractsModule(Protocol):
    ResearchTask: _ContractFactory
    EvidencePack: _ContractFactory
    ClaimSetPayload: _ContractFactory
    EvidenceSpanEntailment: type[object]
    RuntimeBinding: _ContractFactory
    RunConfig: _RunConfigFactory


class _ModelsModule(Protocol):
    ConfiguredModelPort: _ConfiguredModelFactory
    AuthenticatedProviderAdapter: _AuthenticatedProviderAdapterFactory

    def LiteLLMTransport(self) -> object: ...

    def SubscriptionCLITransport(
        self,
        *,
        binding: Mapping[str, object],
        profile: str,
        schema_validator: object,
    ) -> object: ...


class _SourcesModule(Protocol):
    ContentAddressedBlobStore: _BlobStoreFactory

    def create_runtime_source(self, **kwargs: object) -> _RuntimeSource: ...


class _ContractsCodegenModule(Protocol):
    """The package that owns the workspace's JSON Schema implementation."""

    def schema_validator(self) -> object: ...


if TYPE_CHECKING:
    import nodetrust_adjudication

    nodetrust_contracts: _ContractsModule
    nodetrust_contracts_codegen: _ContractsCodegenModule
    nodetrust_graph_projection: _GraphModule
    nodetrust_models: _ModelsModule
    nodetrust_orchestration: _OrchestrationModule
    nodetrust_sources: _SourcesModule
    nodetrust_storage: _StorageModule
else:
    import nodetrust_adjudication
    import nodetrust_contracts
    import nodetrust_contracts_codegen
    import nodetrust_graph_projection
    import nodetrust_models
    import nodetrust_orchestration
    import nodetrust_sources
    import nodetrust_storage


class _FilesystemCheckpointStore:
    """Atomic, retained checkpoints colocated with the durable mailbox volume."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def probe(self) -> None:
        _probe_writable_root(self._root, label="operational checkpoint root")

    def load(self, *, role: str, entity_id: str, as_of: date) -> JsonRecord | None:
        path = self._path(role=role, entity_id=entity_id, as_of=as_of)
        if not path.exists():
            return None
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("checkpoint path is not a retained regular file")
        value: object = json.loads(path.read_bytes())
        if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
            raise RuntimeError("checkpoint is not a JSON object")
        return cast(dict[str, object], value)

    def save(
        self,
        *,
        role: str,
        entity_id: str,
        as_of: date,
        checkpoint: JsonRecord,
    ) -> None:
        path = self._path(role=role, entity_id=entity_id, as_of=as_of)
        payload = json.dumps(
            dict(checkpoint), ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        descriptor, temporary_name = tempfile.mkstemp(prefix=".checkpoint-", dir=self._root)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _path(self, *, role: str, entity_id: str, as_of: date) -> Path:
        identity = f"{role}\0{entity_id}\0{as_of.isoformat()}".encode()
        return self._root / f"{hashlib.sha256(identity).hexdigest()}.json"


class _PlannerRoleRunner:
    """One bounded metadata-only plan step with an encapsulated outbound mailbox."""

    def __init__(self, *, config: ProductionConfig, outbound: _ArtifactMailboxPort) -> None:
        self._config = config
        self._outbound = outbound
        self._ports: Mapping[str, object] | None = None

    def bind_runtime_ports(self, ports: Mapping[str, object]) -> None:
        self._ports = ports

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None:
        if resume_from is not None:
            return None
        ports = _bound_ports(self._ports)
        database = cast(_PlannerDatabaseDelegate, ports["planner_database"])
        model = cast(_ModelDelegate, ports["planning_model"])
        try:
            run_status = database.read_run_status(limit=100)
            claim_status = database.read_claim_status(limit=100)
            if not run_status and not claim_status:
                return None
            response = model.complete(
                role="planner",
                prompt=json.dumps(
                    {"claim_status": claim_status, "run_status": run_status},
                    default=str,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
                schema=cast(type[object], nodetrust_contracts.ResearchTask),
            )
            task = nodetrust_contracts.ResearchTask.model_validate(_model_output(response))
            payload = _contract_mapping(task)
            entity_id = payload.get("entity_id")
            task_id = payload.get("task_id")
            if not isinstance(entity_id, str) or not isinstance(task_id, str):
                raise RuntimeError("planned ResearchTask lacks durable identity")
            self._outbound.publish(
                message_type="ResearchTask",
                payload=nodetrust_orchestration.canonicalize_rfc8785(payload),
                producer_id="planner",
                target_actor="researcher",
                entity_id=entity_id,
                ordering_key=f"{self._config.as_of.isoformat()}-{task_id}",
            )
        except Exception:
            return _attempt_record(
                actor="planner",
                state="partial",
                input_message_type=None,
                output_message_type=None,
                failure_codes=("planner-step-failed",),
                next_options=("retry-next-run",),
                resume_from=resume_from,
            )
        return _attempt_record(
            actor="planner",
            state="processed",
            input_message_type=None,
            output_message_type="ResearchTask",
            failure_codes=(),
            next_options=(),
            resume_from=resume_from,
        )


class _ResearchOperation:
    """Adapt the configured Source port to the public Researcher role-step port."""

    def __init__(self, source: _SourceDelegate) -> None:
        self._source = source

    def research(self, task: object) -> _ContractValue:
        result = self._source.fetch(_contract_mapping(task))
        return nodetrust_contracts.EvidencePack.model_validate(result)


class _ExtractionOperation:
    """Adapt the extraction model to the public Extractor role-step port."""

    def __init__(self, model: _ModelDelegate) -> None:
        self._model = model

    def extract(self, evidence: object) -> _ContractValue:
        response = self._model.complete(
            role="extractor",
            prompt=json.dumps(
                _contract_mapping(evidence),
                separators=(",", ":"),
                sort_keys=True,
            ),
            schema=cast(type[object], nodetrust_contracts.ClaimSetPayload),
        )
        return nodetrust_contracts.ClaimSetPayload.model_validate(_model_output(response))


class _ResearchWorkerRoleRunner:
    """Service the canonical Researcher queue before the canonical Extractor queue."""

    def __init__(self, *, config: ProductionConfig) -> None:
        self._config = config
        self._ports: Mapping[str, object] | None = None

    def bind_runtime_ports(self, ports: Mapping[str, object]) -> None:
        self._ports = ports

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None:
        ports = _bound_ports(self._ports)
        mailbox = ports["mailbox"]
        researcher = nodetrust_orchestration.create_researcher_role_step(
            mailbox,
            _ResearchOperation(cast(_SourceDelegate, ports["source"])),
            owner_id=f"researcher:{self._config.entity_id}",
        )
        result = researcher.run_once()
        if result.state != "idle":
            return _role_step_record(result, resume_from=resume_from)
        extractor = nodetrust_orchestration.create_extractor_role_step(
            mailbox,
            _ExtractionOperation(cast(_ModelDelegate, ports["extraction_model"])),
            owner_id=f"extractor:{self._config.entity_id}",
        )
        return _role_step_record(extractor.run_once(), resume_from=resume_from)


class _ClaimSetSignerRoleRunner:
    """Run exactly one canonical ClaimSetPayload signing attempt."""

    def __init__(self, *, config: ProductionConfig) -> None:
        self._config = config
        self._ports: Mapping[str, object] | None = None

    def bind_runtime_ports(self, ports: Mapping[str, object]) -> None:
        self._ports = ports

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None:
        ports = _bound_ports(self._ports)
        step = nodetrust_orchestration.create_claimset_signer_role_step(
            ports["mailbox"],
            ports["signer"],
            owner_id=f"claimset-signer:{self._config.entity_id}",
            recorded_from=lambda: datetime.now(UTC).isoformat(),
        )
        return _role_step_record(
            step.run_once(),
            resume_from=resume_from,
            failure_code_aliases=_SIGNER_FAILURE_CODE_ALIASES,
        )


class _CommitterRoleRunner:
    """Verify a signed reference before exposing it to commit functions."""

    def __init__(self, *, config: ProductionConfig, verifier: _VerifierDelegate) -> None:
        self._config = config
        self._verifier = verifier
        self._ports: Mapping[str, object] | None = None

    def bind_runtime_ports(self, ports: Mapping[str, object]) -> None:
        self._ports = ports

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None:
        ports = _bound_ports(self._ports)
        trace_recorder: _TraceRecorder | None = None
        if self._config.trace_export_path is not None:
            trace_recorder = _TraceRecorder(
                exporter=_JsonlTraceExporter(self._config.trace_export_path)
            )
        from .knowledge_commands import process_commands

        process_commands(cast(_CommitFunctionsPort, ports["commit_functions"]))
        adjudicating_committer = _AdjudicatingCommitPort(
            judge=ports["judge_model"],
            commit_port=cast(_CommitBatchDelegate, ports["commit_functions"]),
            trace_recorder=trace_recorder,
        )
        step = nodetrust_orchestration.create_committer_role_step(
            ports["mailbox"],
            self._verifier,
            adjudicating_committer,
            owner_id=f"committer:{self._config.entity_id}",
        )
        return _role_step_record(step.run_once(), resume_from=resume_from)


class _ProjectorRoleRunner:
    """Drain one bounded batch through the graph runtime's ordered outbox port."""

    def __init__(self, *, config: ProductionConfig) -> None:
        self._config = config
        self._ports: Mapping[str, object] | None = None

    def bind_runtime_ports(self, ports: Mapping[str, object]) -> None:
        self._ports = ports

    def run_once(self, resume_from: JsonRecord | None) -> JsonRecord | None:
        ports = _bound_ports(self._ports)
        graph = cast(_GraphRuntimeDelegate, ports["graph"])
        try:
            projected_count = graph.apply_available()
            if isinstance(projected_count, bool) or projected_count < 0:
                raise RuntimeError("graph projection returned an invalid count")
        except Exception:
            return _attempt_record(
                actor="projector",
                state="partial",
                input_message_type=None,
                output_message_type=None,
                failure_codes=("projection-step-failed",),
                next_options=("retry-next-run",),
                resume_from=resume_from,
            )
        if projected_count == 0:
            return None
        outcome = _attempt_record(
            actor="projector",
            state="processed",
            input_message_type="OutboxEvent",
            output_message_type=None,
            failure_codes=(),
            next_options=(),
            resume_from=resume_from,
        )
        outcome["projected_count"] = projected_count
        return outcome


def _bound_ports(ports: Mapping[str, object] | None) -> Mapping[str, object]:
    if ports is None:
        raise RuntimeError("production runner is not bound to its role capabilities")
    return ports


def _contract_mapping(value: object) -> dict[str, object]:
    model_dump = getattr(value, "model_dump", None)
    if not callable(model_dump):
        raise RuntimeError("role contract does not expose canonical model serialization")
    dumped: object = model_dump(mode="json")
    if not isinstance(dumped, dict) or not all(isinstance(key, str) for key in dumped):
        raise RuntimeError("role contract did not serialize to a JSON object")
    return cast(dict[str, object], dumped)


class ModelCallFailure(RuntimeError):
    """A closed, secret-free failure whose kind survives the committer boundary."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        super().__init__(f"model call failed ({kind}): {message}")


def _model_output(response: object) -> Mapping[str, object]:
    output = getattr(response, "output", None)
    if not isinstance(output, Mapping) or not all(isinstance(key, str) for key in output):
        # A typed ModelFailure carries a closed kind and a secret-free message; keep them.
        kind, message = getattr(response, "kind", None), getattr(response, "message", None)
        if isinstance(kind, str) and isinstance(message, str):
            raise ModelCallFailure(kind, message)
        raise RuntimeError("model did not return a validated result object")
    return cast(Mapping[str, object], output)


def execute_live_capture(
    *,
    request: Mapping[str, object],
    run_id: str,
    source: _SourceDelegate,
    model: _ModelDelegate,
    recordings: MutableMapping[str, bytes],
    committer: _CaptureCommitter,
) -> Mapping[str, object]:
    """Capture one Source→extractor tracer step using content-addressed exact recordings."""

    _capture_identity(run_id=run_id, replay_of=None)
    source_request_hash = _capture_request_hash("source", request)
    try:
        source_response = _json_mapping(
            source.fetch(deepcopy(dict(request))),
            field_name="source response",
        )
    except Exception:
        return _incomplete_capture(
            run_id=run_id,
            replay_of=None,
            missing_request_hash=source_request_hash,
            failure_category="source_failure",
            next_option="authorized_capture",
        )
    source_record = {
        "kind": "source",
        "request": _json_mapping(request, field_name="source request"),
        "response": source_response,
    }
    prompt = json.dumps(
        source_response,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    model_request = {
        "role": "extractor",
        "prompt": prompt,
        "schema": "ClaimSetPayload",
    }
    model_request_hash = _capture_request_hash("model", model_request)
    try:
        response = model.complete(
            role="extractor",
            prompt=prompt,
            schema=cast(type[object], nodetrust_contracts.ClaimSetPayload),
        )
        model_output = _json_mapping(
            getattr(response, "output", None),
            field_name="model output",
        )
    except Exception:
        return _incomplete_capture(
            run_id=run_id,
            replay_of=None,
            missing_request_hash=model_request_hash,
            failure_category="model_failure",
            next_option="retry_same_binding",
        )

    model_record = {
        "kind": "model",
        "request": model_request,
        "response": {
            "output": model_output,
            "binding_id": _optional_text(response, "binding_id"),
            "provider_request_id": _optional_text(response, "provider_request_id"),
            "request_id": _optional_text(response, "request_id"),
            "usage": _optional_json_mapping(response, "usage"),
        },
    }
    recordings[source_request_hash] = nodetrust_orchestration.canonicalize_rfc8785(
        cast(object, source_record)
    )
    recordings[model_request_hash] = nodetrust_orchestration.canonicalize_rfc8785(
        cast(object, model_record)
    )
    semantic_result = _captured_semantic_result(
        source_response=source_response,
        model_output=model_output,
    )
    semantic_digest = hashlib.sha256(
        nodetrust_orchestration.canonicalize_rfc8785(cast(object, semantic_result))
    ).hexdigest()
    committer.commit(run_id=run_id, semantic_result=semantic_result)
    return {
        "outcome": "completed",
        "run_id": run_id,
        "replay_of": None,
        "semantic_digest": semantic_digest,
        "request_hashes": {
            "source": source_request_hash,
            "model": model_request_hash,
        },
        "failure_categories": [],
        "next_options": [],
    }


def execute_offline_replay(
    *,
    request: Mapping[str, object],
    run_id: str,
    replay_of: str,
    recordings: Mapping[str, bytes],
    committer: _CaptureCommitter,
) -> Mapping[str, object]:
    """Replay the tracer step from exact bytes without accepting any live capability."""

    _capture_identity(run_id=run_id, replay_of=replay_of)
    source_request_hash = _capture_request_hash("source", request)
    raw_source = recordings.get(source_request_hash)
    if raw_source is None:
        return _incomplete_capture(
            run_id=run_id,
            replay_of=replay_of,
            missing_request_hash=source_request_hash,
            failure_category="recording_miss",
            next_option="authorized_capture",
        )
    source_record = _recording(raw_source, kind="source")
    source_response = _json_mapping(
        source_record.get("response"),
        field_name="recorded source response",
    )
    prompt = json.dumps(
        source_response,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    model_request = {
        "role": "extractor",
        "prompt": prompt,
        "schema": "ClaimSetPayload",
    }
    model_request_hash = _capture_request_hash("model", model_request)
    raw_model = recordings.get(model_request_hash)
    if raw_model is None:
        return _incomplete_capture(
            run_id=run_id,
            replay_of=replay_of,
            missing_request_hash=model_request_hash,
            failure_category="recording_miss",
            next_option="authorized_capture",
        )
    model_record = _recording(raw_model, kind="model")
    model_response = _json_mapping(
        model_record.get("response"),
        field_name="recorded model response",
    )
    model_output = _json_mapping(
        model_response.get("output"),
        field_name="recorded model output",
    )
    semantic_result = _captured_semantic_result(
        source_response=source_response,
        model_output=model_output,
    )
    semantic_digest = hashlib.sha256(
        nodetrust_orchestration.canonicalize_rfc8785(cast(object, semantic_result))
    ).hexdigest()
    committer.commit(run_id=run_id, semantic_result=semantic_result)
    return {
        "outcome": "completed",
        "run_id": run_id,
        "replay_of": replay_of,
        "semantic_digest": semantic_digest,
        "request_hashes": {
            "source": source_request_hash,
            "model": model_request_hash,
        },
        "failure_categories": [],
        "next_options": [],
    }


def _capture_request_hash(kind: str, request: Mapping[str, object]) -> str:
    payload = {"kind": kind, "request": _json_mapping(request, field_name=f"{kind} request")}
    return (
        "sha256:"
        + hashlib.sha256(
            nodetrust_orchestration.canonicalize_rfc8785(cast(object, payload))
        ).hexdigest()
    )


def _captured_semantic_result(
    *,
    source_response: Mapping[str, object],
    model_output: Mapping[str, object],
) -> dict[str, object]:
    return {
        "source_response": deepcopy(dict(source_response)),
        "model_output": deepcopy(dict(model_output)),
    }


def _recording(raw: bytes, *, kind: str) -> Mapping[str, object]:
    try:
        value: object = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{kind} recording is not canonical JSON") from error
    record = _json_mapping(value, field_name=f"{kind} recording")
    if record.get("kind") != kind:
        raise ValueError(f"{kind} recording has the wrong kind")
    canonical = nodetrust_orchestration.canonicalize_rfc8785(cast(object, record))
    if canonical != raw:
        raise ValueError(f"{kind} recording bytes are not canonical")
    return record


def _json_mapping(value: object, *, field_name: str) -> dict[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field_name} must be a JSON object")
    try:
        encoded = json.dumps(
            dict(value),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        decoded: object = json.loads(encoded)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must contain only JSON values") from error
    if not isinstance(decoded, dict):
        raise AssertionError("JSON object round trip changed its root type")
    return cast(dict[str, object], decoded)


def _optional_text(value: object, attribute: str) -> str | None:
    item = getattr(value, attribute, None)
    return item if isinstance(item, str) and item else None


def _optional_json_mapping(value: object, attribute: str) -> Mapping[str, object] | None:
    item = getattr(value, attribute, None)
    return None if item is None else _json_mapping(item, field_name=attribute)


def _capture_identity(*, run_id: str, replay_of: str | None) -> None:
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be a nonblank string")
    if replay_of is not None:
        if not isinstance(replay_of, str) or not replay_of.strip():
            raise ValueError("replay_of must be a nonblank string")
        if replay_of == run_id:
            raise ValueError("replay requires a distinct run identity")


def _incomplete_capture(
    *,
    run_id: str,
    replay_of: str | None,
    missing_request_hash: str,
    failure_category: str,
    next_option: str,
) -> Mapping[str, object]:
    return {
        "outcome": "incomplete",
        "run_id": run_id,
        "replay_of": replay_of,
        "semantic_digest": None,
        "missing_request_hash": missing_request_hash,
        "failure_categories": [failure_category],
        "next_options": [next_option],
    }


def _role_step_record(
    result: _RoleStepResultPort,
    *,
    resume_from: JsonRecord | None,
    failure_code_aliases: Mapping[str, str] | None = None,
) -> dict[str, object] | None:
    if result.state == "idle":
        return None
    return _attempt_record(
        actor=result.actor,
        state=result.state,
        input_message_type=result.input_message_type,
        output_message_type=result.output_message_type,
        failure_codes=tuple(
            (failure_code_aliases or {}).get(code, code) for code in result.failure_codes
        ),
        next_options=result.next_options,
        resume_from=resume_from,
    )


def _attempt_record(
    *,
    actor: str,
    state: str,
    input_message_type: str | None,
    output_message_type: str | None,
    failure_codes: Sequence[str],
    next_options: Sequence[str],
    resume_from: JsonRecord | None,
) -> dict[str, object]:
    outcome: dict[str, object] = {
        "run_id": str(uuid4()),
        "actor": actor,
        "state": state,
        "input_message_type": input_message_type,
        "output_message_type": output_message_type,
        "failure_codes": list(failure_codes),
        "next_options": list(next_options),
    }
    if resume_from is not None:
        predecessor = resume_from.get("run_id")
        if isinstance(predecessor, str):
            outcome["predecessor_run_id"] = predecessor
    return outcome


class _PlannerDatabasePort:
    """Worker-facing metadata around the storage-owned Planner adapter."""

    database_role = "nodetrust_planner"
    read_only = True
    rls_scoped = True

    def __init__(self, delegate: _PlannerDatabaseDelegate) -> None:
        self._delegate = delegate

    def probe(self) -> None:
        self._delegate.probe()

    def read_claim_status(self, *, limit: int) -> object:
        return self._delegate.read_claim_status(limit=limit)

    def read_run_status(self, *, limit: int) -> object:
        return self._delegate.read_run_status(limit=limit)


class _CommitterDatabasePort:
    """Probe-only process capability around the storage-owned Committer adapter."""

    database_role = "nodetrust_committer"
    read_only = False
    rls_scoped = True

    def __init__(self, delegate: _CommitterDatabaseDelegate) -> None:
        self._delegate = delegate

    def probe(self) -> None:
        self._delegate.probe()


class _CommitFunctionsPort:
    """The only Committer write surface: the public SECURITY DEFINER operation."""

    security_definer = True
    direct_fact_dml = False

    def __init__(self, delegate: _CommitterDatabaseDelegate) -> None:
        self._delegate = delegate

    def commit(self, verified_claimset: object) -> Mapping[str, object]:
        """Legacy authenticated payload call retained for old role-boundary consumers."""

        if not all(
            getattr(verified_claimset, attribute, False) is True
            for attribute in (
                "signature_verified",
                "payload_digest_verified",
                "semantic_digest_verified",
            )
        ):
            raise RuntimeError("Committer requires an authenticated ClaimSet")
        payload = getattr(verified_claimset, "payload", None)
        if not isinstance(payload, Mapping) or not all(isinstance(key, str) for key in payload):
            raise RuntimeError("verified ClaimSet payload is not a JSON object")
        result = self._delegate.commit_claimset(dict(payload))
        if not isinstance(result, Mapping):
            raise RuntimeError("commit function returned an invalid result")
        return cast(Mapping[str, object], result)

    def commit_batch(self, commit_batch: Mapping[str, object]) -> Mapping[str, object]:
        """Invoke the one storage function after Committer-side adjudication."""

        if not isinstance(commit_batch, Mapping) or not all(
            isinstance(key, str) for key in commit_batch
        ):
            raise RuntimeError("Committer commit aggregate is not a JSON object")
        claims = cast(
            Mapping[str, object],
            cast(Mapping[str, object], commit_batch["signed_claimset"])["payload"],
        )["claims"]
        workbench = any(
            claim.get("extractor_version") == "workbench-1"
            for claim in cast(list[dict[str, object]], claims)
        )
        result: object
        if workbench:
            from .knowledge_commands import require_control_paths

            require_control_paths()
            from nodetrust_sources.approvals import SourceApprovals, approval_path

            records = cast(list[dict[str, object]], commit_batch["source_records"])
            policies = SourceApprovals(approval_path())
            with policies.locked():
                policies.require_current(records)
                payload = cast(
                    Mapping[str, object],
                    cast(Mapping[str, object], commit_batch["signed_claimset"])["payload"],
                )
                policies.require_claim_scope(
                    records,
                    cast(list[dict[str, object]], claims),
                    cast(list[dict[str, object]], payload["evidence"]),
                )
                prepared = self._delegate.prepare_knowledge_change(deepcopy(dict(commit_batch)))
            if not isinstance(prepared, Mapping):
                raise RuntimeError("Invalid prepared database receipt")
            result = {
                **prepared,
                "source_policies": [
                    record
                    for record in records
                    if str(record.get("source_key", "")).startswith("custom-web-")
                ],
            }
        else:
            result = self._delegate.commit_claimset(deepcopy(dict(commit_batch)))
        if not isinstance(result, Mapping):
            raise RuntimeError("commit function returned an invalid result")
        return cast(Mapping[str, object], result)

    def decide_knowledge_change(self, run_id: str, batch_hash: str, action: str) -> object:
        return self._delegate.decide_knowledge_change(run_id, batch_hash, action)

    def entity_names(self, entity_id: str) -> list[str]:
        """Read-only: the names under which the investigation's target entity is recorded."""
        return self._delegate.entity_names(entity_id)

    def fact_state(self, fact_id: str) -> dict[str, object] | None:
        """Read-only: one fact's highest version and its current accepted record, if any."""
        return self._delegate.fact_state(fact_id)

    def commit_gleif_seed(self, records: object) -> object:
        """Official-register companies, rebuilt by the Committer from the retrieved documents."""
        return self._delegate.commit_gleif_seed(records)

    def commit_corpus_batch(self, batch: object) -> object:
        """Evidenced trade names: one retained page, one span, one alias per call."""
        return self._delegate.commit_corpus_batch(batch)

    def record_follow_up(self, decision: object, task: object) -> object:
        return self._delegate.record_follow_up(decision, task)

    def resolve_entity(self, left_id: object, right_id: object, decision: object) -> object:
        return self._delegate.resolve_entity(left_id, right_id, decision)

    def retire_fact(self, fact_id: object, evidence: object) -> object:
        return self._delegate.retire_fact(fact_id, evidence)


class _CollectingCommitPort:
    """Collect the public Adjudicator aggregate before the sole database call."""

    def __init__(self) -> None:
        self.aggregate: Mapping[str, object] | None = None

    def commit(self, aggregate: object) -> None:
        if self.aggregate is not None:
            raise RuntimeError("adjudication emitted more than one aggregate")
        if not isinstance(aggregate, Mapping) or not all(isinstance(key, str) for key in aggregate):
            raise RuntimeError("adjudication aggregate is not a JSON object")
        self.aggregate = deepcopy(dict(aggregate))


def _coalesce_judged_evidence(
    records: Sequence[Mapping[str, object]],
) -> list[Mapping[str, object]]:
    by_id: dict[str, Mapping[str, object]] = {}
    for record in records:
        identifier = _required_text(record.get("evidence_id"), field_name="evidence_id")
        previous = by_id.get(identifier)
        if previous is not None:
            comparable = []
            for value in (previous, record):
                normalized = deepcopy(dict(value))
                entailment = dict(cast(Mapping[str, object], normalized["entailment"]))
                entailment.pop("judged_at", None)
                normalized["entailment"] = entailment
                comparable.append(normalized)
            if comparable[0] != comparable[1]:
                raise ValueError(
                    "Shared evidence received conflicting judgments; separate the claims before preparing"
                )
        else:
            by_id[identifier] = record
    return list(by_id.values())


class _AdjudicatingCommitPort:
    """Make adjudication an unavoidable predecessor of the storage capability."""

    _DETERMINISTIC_EXTRACTORS: Final = frozenset({"gleif-json-pointer-v1"})

    def __init__(
        self,
        *,
        judge: object,
        commit_port: _CommitBatchDelegate,
        trace_recorder: object | None = None,
        judge_factory: Callable[[], object] | None = None,
        link_target: Callable[[str, Mapping[str, object]], Mapping[str, object]] | None = None,
        fact_state: Callable[[str], Mapping[str, object] | None] | None = None,
    ) -> None:
        self._judge = judge
        self._commit_port = commit_port
        # Links names of the analyst's research target to that entity before adjudication; the
        # judge and the span checks still decide whether anything is accepted.
        self._link_target = link_target
        # A model claim is adjudicated as a new fact; the relationship may already be known.
        self._fact_state = fact_state
        self._trace_recorder = trace_recorder
        self._judge_factory = judge_factory
        self._run_judges: dict[str, object] = {}

    def commit(self, verified_claimset: object) -> Mapping[str, object]:
        payload = _authenticated_claimset_payload(verified_claimset)
        claims = _record_sequence(payload.get("claims"), field_name="claims")
        evidence = _record_sequence(payload.get("evidence"), field_name="evidence")
        evidence_by_id = {
            _required_text(item.get("evidence_id"), field_name="evidence_id"): item
            for item in evidence
        }
        source_records = _claimset_source_records(payload, evidence=evidence)

        decision_events: list[Mapping[str, object]] = []
        judged_evidence: list[Mapping[str, object]] = []
        fact_projections: list[Mapping[str, object]] = []
        entity_projections: list[Mapping[str, object]] = []
        follow_up_tasks: list[Mapping[str, object]] = []
        run_id = _required_text(payload.get("run_id"), field_name="run_id")
        if self._judge_factory is not None:
            # Runtime request limits belong to this preparation, not the daemon's lifetime.
            # Keep the same bounded instance for retries of an unfinished preparation.
            if run_id not in self._run_judges:
                self._run_judges[run_id] = self._judge_factory()
            self._judge = self._run_judges[run_id]
        claimset_id = _required_text(payload.get("claimset_id"), field_name="claimset_id")
        config_hash = _required_text(
            payload.get("producer_config_hash"), field_name="producer_config_hash"
        )
        # Built once per commit, not once per claim: every model-judged claim in this batch is
        # part of the same Committer run and must land under one shared Langfuse trace_id, not
        # scatter across as many disconnected traces as there are claims. `TracedModelPort`
        # already keeps one trace_id per instance across every call it makes (see its own
        # tests) — the bug this fixes is one instance per claim, not the instance itself.
        traced_judge: object | None = None
        if self._trace_recorder is not None:
            traced_judge = trace_instrumentation.TracedModelPort(
                delegate=cast(_JudgeDelegate, self._judge),
                recorder=cast(_TraceRecorder, self._trace_recorder),
                context=trace_instrumentation.SpanContext(
                    run_id=run_id,
                    config_hash=config_hash,
                    sim_date=_required_text(payload.get("as_of"), field_name="as_of"),
                    agent="committer",
                ),
            )
        for claim in claims:
            extractor_version = _required_text(
                claim.get("extractor_version"),
                field_name="extractor_version",
            )
            selected_evidence = _claim_evidence(claim, evidence_by_id)
            aggregate: Mapping[str, object]
            if extractor_version in self._DETERMINISTIC_EXTRACTORS:
                aggregate = _deterministic_claim_aggregate(
                    payload=payload,
                    claim=claim,
                    evidence=selected_evidence,
                )
            else:
                if self._link_target is not None:
                    claim = dict(self._link_target(run_id, claim))
                aggregate = self._adjudicate_model_claim(
                    verified_claimset=verified_claimset,
                    payload=payload,
                    claim=claim,
                    evidence=selected_evidence,
                    traced_judge=traced_judge,
                )
                aggregate = self._against_known_facts(
                    aggregate,
                    verified_claimset=verified_claimset,
                    payload=payload,
                    claim=claim,
                    evidence=selected_evidence,
                    traced_judge=traced_judge,
                )
            decision = aggregate.get("decision_event")
            if not isinstance(decision, Mapping):
                raise RuntimeError("adjudication did not emit one DecisionEvent")
            decision_events.append(deepcopy(dict(decision)))
            judged_evidence.extend(
                _record_sequence(
                    aggregate.get("judged_evidence"),
                    field_name="judged_evidence",
                )
            )
            fact_projections.extend(
                _record_sequence(
                    aggregate.get("fact_projections"),
                    field_name="fact_projections",
                )
            )
            entity_projections.extend(
                _record_sequence(
                    aggregate.get("entity_projections", []), field_name="entity_projections"
                )
            )
            follow_up_tasks.extend(
                _record_sequence(
                    aggregate.get("follow_up_tasks"),
                    field_name="follow_up_tasks",
                )
            )

        # `VerifiedClaimSet` (nodetrust_orchestration.signing) exposes only `payload` plus its
        # three verification booleans — the signed envelope that carried run/claimset identity
        # does not survive verification. `commit_claimset` (0033) nonetheless checks
        # `signed_claimset.envelope.protected.{run_id,claimset_id}` for self-consistency against
        # the payload. Reconstructing that stub from the payload's own already-authenticated
        # identity fields (checked True by `_authenticated_claimset_payload` above) satisfies
        # that consistency check without asserting a signature this layer cannot verify.
        semantic_digest = hashlib.sha256(
            nodetrust_orchestration.canonicalize_rfc8785(
                cast(
                    object,
                    sorted(
                        _required_text(claim.get("semantic_digest"), field_name="semantic_digest")
                        for claim in claims
                    ),
                )
            )
        ).hexdigest()
        now = datetime.now(UTC).isoformat()
        commit_batch = {
            "signed_claimset": {
                "payload": deepcopy(payload),
                "envelope": {"protected": {"run_id": run_id, "claimset_id": claimset_id}},
            },
            # CTR-023 lineage belongs to the signed Producer artifact.  Reconstructing it
            # here (or accepting an empty list) would let a valid decision reach the one
            # storage door without the source record its evidence names.
            "source_records": source_records,
            "document_versions": deepcopy(payload.get("document_versions", [])),
            "judged_evidence": _coalesce_judged_evidence(judged_evidence),
            "decision_events": decision_events,
            "fact_projections": fact_projections,
            "entity_projections": entity_projections,
            "follow_up_tasks": follow_up_tasks,
            "run_state": {
                "run_id": run_id,
                "config_hash": config_hash,
                "attempt_number": 1,
                "started_at": now,
                "recorded_from": now,
                "semantic_projection": {"semantic_digest": semantic_digest},
                "state": {
                    "state": "checkpointing",
                    "checkpoint_id": str(uuid4()),
                    "verification_state": "pending",
                },
            },
        }
        result = self._commit_port.commit_batch(commit_batch)
        receipt_root = os.environ.get("NODETRUST_WORKBENCH_RECEIPTS")
        if receipt_root:
            from .knowledge_commands import write_receipt

            write_receipt(
                Path(receipt_root),
                {
                    "run_id": run_id,
                    "accepted_facts": [str(fact["fact_id"]) for fact in fact_projections],
                    "decisions": [dict(decision) for decision in decision_events],
                    "committed_at": datetime.now(UTC).isoformat()
                    if result.get("status") == "committed"
                    else None,
                    "claimset_id": payload["claimset_id"],
                    "ingestion_config_hash": payload["producer_config_hash"],
                    **dict(result),
                },
            )
        self._run_judges.pop(run_id, None)
        return result

    def _against_known_facts(
        self,
        aggregate: Mapping[str, object],
        *,
        verified_claimset: object,
        payload: Mapping[str, object],
        claim: Mapping[str, object],
        evidence: Sequence[Mapping[str, object]],
        traced_judge: object | None,
    ) -> Mapping[str, object]:
        """Reconcile a created fact with what the database already holds for its identity.

        An accepted, current fact is re-verified (maintained) rather than inserted twice. A fact
        whose versions were all closed by an undo keeps that history; the new belief is its next
        version.
        """
        if self._fact_state is None:
            return aggregate
        projections = _record_sequence(
            aggregate.get("fact_projections", []), field_name="fact_projections"
        )
        renumbered: list[Mapping[str, object]] = []
        for projection in projections:
            fact_id = _required_text(projection.get("fact_id"), field_name="fact_id")
            state = self._fact_state(fact_id) if projection.get("change_op") == "create" else None
            if state is None:
                renumbered.append(projection)
            elif isinstance(state.get("current"), Mapping):
                return self._adjudicate_model_claim(
                    verified_claimset=verified_claimset,
                    payload=payload,
                    claim=claim,
                    evidence=evidence,
                    traced_judge=traced_judge,
                    existing_fact=cast(Mapping[str, object], state["current"]),
                )
            else:
                version = state.get("max_version")
                if not isinstance(version, int) or isinstance(version, bool):
                    raise RuntimeError("fact state has no version number")
                renumbered.append({**projection, "version_no": version + 1})
        return {**aggregate, "fact_projections": renumbered}

    def _adjudicate_model_claim(
        self,
        *,
        verified_claimset: object,
        payload: Mapping[str, object],
        claim: Mapping[str, object],
        evidence: Sequence[Mapping[str, object]],
        traced_judge: object | None = None,
        existing_fact: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        del verified_claimset
        # `traced_judge` is built once per commit (see `commit()`) so every claim in one run
        # shares one Langfuse trace_id instead of each claim opening its own disconnected trace.
        judge = cast(_JudgeDelegate, traced_judge if traced_judge is not None else self._judge)
        sink = _CollectingCommitPort()
        policy = nodetrust_adjudication.EvidencePolicy(
            policy_version="006-live-independent-source-mentions-v2",
            allow_source_scoped_candidates=claim.get("extractor_version") == "workbench-1",
            minimum_creation_independence_groups=1,
            authoritative_source_rank_max=1,
            max_follow_up_tasks=1,
            allowed_follow_up_sources=("approved_web", "gleif"),
            follow_up_budget={
                "max_tokens_in": 1024,
                "max_tokens_out": 256,
                "max_cost_usd": 0.25,
                "max_tool_calls": 2,
                "max_wall_seconds": 30,
            },
        )
        selected_payload = deepcopy(dict(payload))
        selected_payload["claims"] = [deepcopy(dict(claim))]
        selected_payload["evidence"] = [deepcopy(dict(item)) for item in evidence]
        authenticated = {
            "payload": selected_payload,
            "signature_verified": True,
            "payload_digest_verified": True,
            "semantic_digest_verified": True,
        }
        source_groups = {
            str(source["source_id"]): _required_text(
                cast(Mapping[str, object], source["independence"])["independence_group"],
                field_name="source.independence_group",
            )
            for source in _record_sequence(
                payload.get("source_records"), field_name="source_records"
            )
        }
        contexts = {
            _required_text(item.get("evidence_id"), field_name="evidence_id"): {
                "origin_id": _required_text(
                    source_groups.get(str(item.get("source_id"))),
                    field_name="source.independence_group",
                ),
                "source_authority_rank": _source_authority_rank(item),
            }
            for item in evidence
        }
        adjudicator = nodetrust_adjudication.Adjudicator(
            judge=judge,
            commit_port=sink,
            policy=policy,
        )
        adjudicator.adjudicate(
            authenticated,
            evidence_contexts=contexts,
            decided_at=datetime.now(UTC).isoformat(),
            existing_fact=existing_fact,
            change_signal={"kind": "create" if existing_fact is None else "maintain"},
        )
        if sink.aggregate is None:
            raise RuntimeError("adjudication completed without a commit aggregate")
        return sink.aggregate


def _authenticated_claimset_payload(value: object) -> dict[str, object]:
    for attribute in (
        "signature_verified",
        "payload_digest_verified",
        "semantic_digest_verified",
    ):
        if getattr(value, attribute, False) is not True:
            raise RuntimeError("Committer requires an authenticated ClaimSet")
    payload = getattr(value, "payload", None)
    if not isinstance(payload, Mapping) or not all(isinstance(key, str) for key in payload):
        raise RuntimeError("verified ClaimSet payload is not a JSON object")
    return deepcopy(dict(payload))


def _record_sequence(value: object, *, field_name: str) -> list[dict[str, object]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise RuntimeError(f"{field_name} must be an array of objects")
    records: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, Mapping) or not all(isinstance(key, str) for key in item):
            raise RuntimeError(f"{field_name} must be an array of objects")
        records.append(deepcopy(dict(item)))
    return records


def _claimset_source_records(
    payload: Mapping[str, object], *, evidence: Sequence[Mapping[str, object]]
) -> list[dict[str, object]]:
    """Return the exact signed CTR-023 closure for the evidence being committed.

    The source registry record is trusted only when the Producer signed it alongside the
    evidence that cites it.  A committer may validate this closure, but must never fill it in
    from its own configuration: that would reintroduce the missing-lineage bypass this seam
    exists to prevent.
    """

    raw_source_records = payload.get("source_records")
    records = (
        []
        if raw_source_records is None
        else _record_sequence(raw_source_records, field_name="source_records")
    )
    by_source_id: dict[str, dict[str, object]] = {}
    for record in records:
        source_id = _required_text(record.get("source_id"), field_name="source_records.source_id")
        if source_id in by_source_id:
            raise RuntimeError("source lineage contains duplicate source records")
        by_source_id[source_id] = record

    evidence_source_ids = {
        _required_text(item.get("source_id"), field_name="evidence.source_id") for item in evidence
    }
    if set(by_source_id) != evidence_source_ids:
        raise RuntimeError("source lineage must exactly cover the evidence sources")
    return [deepcopy(by_source_id[source_id]) for source_id in sorted(by_source_id)]


def _required_text(value: object, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"{field_name} must be nonblank")
    return value


def _claim_evidence(
    claim: Mapping[str, object],
    evidence_by_id: Mapping[str, Mapping[str, object]],
) -> list[dict[str, object]]:
    raw_refs = claim.get("evidence_ids")
    if not isinstance(raw_refs, Sequence) or isinstance(raw_refs, (str, bytes, bytearray)):
        raise RuntimeError("claim evidence_ids must be an array")
    refs = [_required_text(item, field_name="claim evidence_id") for item in raw_refs]
    if not refs or len(refs) != len(set(refs)):
        raise RuntimeError("claim evidence_ids must be nonempty and unique")
    selected: list[dict[str, object]] = []
    for evidence_id in refs:
        proposal = evidence_by_id.get(evidence_id)
        if proposal is None:
            raise RuntimeError("claim evidence reference is missing")
        selected.append(deepcopy(dict(proposal)))
    return selected


def _source_authority_rank(proposal: Mapping[str, object]) -> int:
    retrieval = proposal.get("retrieval_context")
    adapter_id = retrieval.get("adapter_id") if isinstance(retrieval, Mapping) else None
    return 1 if adapter_id in {"gleif", "official-register"} else 2


def _deterministic_claim_aggregate(
    *,
    payload: Mapping[str, object],
    claim: Mapping[str, object],
    evidence: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    if str(claim.get("extractor_provider")).casefold() != "deterministic":
        raise RuntimeError("deterministic extractor version requires deterministic provider")
    claim_id = _required_text(claim.get("claim_id"), field_name="claim_id")
    run_id = _required_text(
        claim.get("run_id", payload.get("run_id")),
        field_name="run_id",
    )
    config_hash = _required_text(
        payload.get("producer_config_hash"),
        field_name="producer_config_hash",
    )
    decided_at = datetime.now(UTC).isoformat()
    fact_id = str(uuid5(NAMESPACE_URL, f"nodetrust:fact:{claim_id}"))
    evidence_ids = [
        _required_text(item.get("evidence_id"), field_name="evidence_id") for item in evidence
    ]
    decision = {
        "decision_id": str(uuid5(NAMESPACE_URL, f"nodetrust:decision:{run_id}:{claim_id}")),
        "claim_id": claim_id,
        "run_id": run_id,
        "config_hash": config_hash,
        "policy_version": "adjudication-deterministic-v1",
        "decided_at": decided_at,
        "disposition": "accept",
        "reason_codes": ["authoritative_source"],
        "reason_detail": "deterministic projection from a labelled authoritative register field",
        "bar": "single_authoritative",
        "evidence_bar": "single_authoritative",
        "evidence_assessment": {
            "result": "met",
            "evidence_refs": evidence_ids,
            "independence_groups": ["gleif"],
        },
        "extractor_provider": "deterministic",
        "judge_provider": None,
        "accepted_fact_refs": [fact_id],
    }
    judged = [
        {
            **deepcopy(dict(item)),
            "entailment": {
                "verdict": "entailed",
                "method": "gleif-json-pointer-v1",
            },
            "independence_group": "gleif",
            "source_authority_rank": 1,
        }
        for item in evidence
    ]
    subject = claim.get("subject_ref")
    object_ref = claim.get("object_ref")
    if not isinstance(subject, Mapping) or not isinstance(object_ref, Mapping):
        raise RuntimeError("deterministic claim requires resolved subject and object")
    raw_qualifiers = claim.get("qualifiers", {})
    fact = {
        "fact_id": fact_id,
        "version_no": 1,
        "subject_id": _required_text(subject.get("entity_id"), field_name="subject_id"),
        "predicate": _required_text(claim.get("predicate"), field_name="predicate"),
        "object_id": _required_text(object_ref.get("entity_id"), field_name="object_id"),
        "qualifiers": deepcopy(dict(raw_qualifiers)) if isinstance(raw_qualifiers, Mapping) else {},
        "valid_from": claim.get("valid_from"),
        "valid_to": claim.get("valid_to"),
        "date_unknown_reason": claim.get("date_unknown_reason"),
        "recorded_from": decided_at,
        "recorded_to": None,
        "status": "accepted",
        "change_op": "create",
        "evidence_ids": evidence_ids,
        "independence_groups": ["gleif"],
        "confidence": 1.0,
        "last_verified_at": decided_at,
        "retirement_evidence_id": None,
        "policy_version": "adjudication-deterministic-v1",
        "extractor_version": "gleif-json-pointer-v1",
        "taxonomy_version": str(claim.get("taxonomy_version", "taxonomy-1.0.0")),
        "run_id": run_id,
    }
    return {
        "decision_event": decision,
        "judged_evidence": judged,
        "fact_projections": [fact],
        "follow_up_tasks": [],
        "absence_observations": [],
    }


class _ProjectorDatabasePort:
    """Naming adapter over the storage-owned projector capability."""

    database_role = "nodetrust_projector"
    read_only = False
    rls_scoped = True

    def __init__(self, delegate: _ProjectorDatabaseDelegate) -> None:
        self._delegate = delegate

    def probe(self) -> None:
        self._delegate.probe()

    def read_outbox(self, *, after_position: int, limit: int) -> tuple[object, ...]:
        rows = self._delegate.read_outbox(after_event_id=after_position, limit=limit)
        if not isinstance(rows, Sequence):
            raise RuntimeError("projector outbox read returned an invalid result")
        return tuple(rows)

    def acknowledge(self, position: int) -> None:
        self._delegate.mark_projected(position)

    def read_after(self, event_id: int) -> Sequence[object]:
        return self.read_outbox(after_position=event_id, limit=100)


def _load_verified_prompt(identity: Mapping[str, object] | None) -> tuple[str, str]:
    """Load the frozen judge instruction only after verifying its pinned identity."""

    if not isinstance(identity, Mapping):
        raise ValueError("judge prompt identity is required")
    path_value = identity.get("path")
    version = identity.get("version")
    expected_digest = identity.get("sha256")
    if (
        not isinstance(path_value, str)
        or not isinstance(version, str)
        or not version.strip()
        or not isinstance(expected_digest, str)
        or _SHA256_HEX.fullmatch(expected_digest) is None
    ):
        raise ValueError("judge prompt identity is invalid")
    relative_path = Path(path_value)
    repository_root = Path(__file__).resolve().parents[4]
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise ValueError("judge prompt path escapes the repository")
    prompt_path = (repository_root / relative_path).resolve()
    try:
        prompt_path.relative_to(repository_root)
        metadata = prompt_path.stat()
        if not prompt_path.is_file() or metadata.st_size > _MAX_PROMPT_BYTES:
            raise ValueError("judge prompt asset is invalid")
        prompt = prompt_path.read_text(encoding="utf-8")
    except OSError as error:
        raise ValueError("judge prompt asset is unavailable") from error
    actual_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(actual_digest, expected_digest):
        raise ValueError("judge prompt asset does not match its frozen digest")
    return prompt, version


def _judge_prompt(*, pinned_prompt: str | None, runtime_input: Mapping[str, object]) -> str:
    if not isinstance(pinned_prompt, str):
        raise RuntimeError("judge prompt was not verified at composition time")
    return (
        pinned_prompt
        + "\n"
        + json.dumps(
            runtime_input,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    )


class _AuthenticatedModelPort:
    """Role-fixed worker facade over the public authenticated model adapter."""

    def __init__(
        self,
        *,
        role: str,
        delegate: object,
        provider: str | None = None,
        model: str | None = None,
        model_version: str | None = None,
        prompt_identity: Mapping[str, object] | None = None,
    ) -> None:
        self._role = role
        self._delegate = delegate
        self.provider = provider or "unbound-provider"
        self.model = model or "unbound-model"
        self.model_version = model_version or "unbound-version"
        self._pinned_prompt: str | None = None
        self.prompt_version = "unbound-prompt"
        if role == "judge":
            self._pinned_prompt, self.prompt_version = _load_verified_prompt(prompt_identity)

    def probe(self) -> None:
        """Construction validates all model policy; probes must not send model traffic."""

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        if role != self._role:
            raise ValueError("model port is bound to a different role")
        complete = getattr(self._delegate, "complete", None)
        if not callable(complete):
            raise RuntimeError("authenticated model adapter is unavailable")
        # `ConfiguredModelPort` (the CLI-transport delegate) looks up its bound assignment by
        # role and requires it; `AuthenticatedProviderAdapter` (the LiteLLM delegate) already
        # closes over one role and takes none. This method previously always omitted it, which
        # only ever exercised the LiteLLM path — nothing had driven a live CLI judge or
        # extractor through this exact wrapper before (both prior live proofs called
        # `SubscriptionCLITransport` directly), so the mismatch went unnoticed. Checked by
        # inspecting the delegate's own signature, not its class, so a test's monkeypatched
        # delegate (a plain recorder function, not a real adapter instance) is still handled
        # correctly.
        if "role" in inspect.signature(complete).parameters:
            return complete(role=role, prompt=prompt, schema=schema)
        return complete(prompt=prompt, schema=schema)

    def judge(
        self,
        *,
        claim: Mapping[str, object],
        proposal: Mapping[str, object],
    ) -> Mapping[str, object]:
        """Ask only the bounded entailment question and retain trusted provenance locally."""

        if self._role != "judge":
            raise RuntimeError("only the bound judge model may adjudicate evidence")
        judged_at = datetime.now(UTC).isoformat()
        response = self.complete(
            role="judge",
            prompt=_judge_prompt(
                pinned_prompt=self._pinned_prompt,
                runtime_input={
                    "trusted_input": {
                        "judge_provider": self.provider,
                        "judge_model": self.model,
                        "judge_model_version": self.model_version,
                        "judge_prompt_version": self.prompt_version,
                        "judged_at": judged_at,
                    },
                    "untrusted_input": {
                        "claim": deepcopy(dict(claim)),
                        "evidence_proposal": deepcopy(dict(proposal)),
                    },
                },
            ),
            schema=nodetrust_contracts.EvidenceSpanEntailment,
        )
        output = _model_output(response)
        return {
            "verdict": output.get("verdict"),
            "judged_against": output.get("judged_against"),
        }


class _ResearchSourceComposition:
    """Resolve one ResearchTask source key through the closed Source registry."""

    def __init__(
        self,
        *,
        source_routes: Mapping[str, Mapping[str, object]],
        world_clock: Mapping[str, object],
        retained_blob_root: Path,
        max_source_requests: int,
        runtime_source_factory: _RuntimeSourceFactory,
    ) -> None:
        if (
            isinstance(max_source_requests, bool)
            or not isinstance(max_source_requests, int)
            or max_source_requests < 1
        ):
            raise ValueError("max_source_requests must be a positive integer")
        _require_retained_blob_root(retained_blob_root)
        self._routes = MappingProxyType(
            {key: MappingProxyType(deepcopy(dict(route))) for key, route in source_routes.items()}
        )
        self._world_clock = MappingProxyType(dict(world_clock))
        self._retained_blob_root = retained_blob_root
        self._max_source_requests = max_source_requests
        self._runtime_source_factory = runtime_source_factory
        self._source_requests = 0

    def probe(self) -> None:
        _require_retained_blob_root(self._retained_blob_root)

    def fetch(self, task: Mapping[str, object]) -> object:
        route = self._select_route(task)
        if self._source_requests >= self._max_source_requests:
            raise ValueError("configured Source request budget is exhausted")

        request = route.get("request")
        source = route.get("source")
        adapter_id = route.get("adapter_id")
        if (
            not isinstance(request, Mapping)
            or not isinstance(source, Mapping)
            or not isinstance(adapter_id, str)
            or adapter_id not in _RESEARCH_SOURCE_ADAPTERS
        ):
            raise ValueError("configured Source route is incomplete")

        store = nodetrust_sources.ContentAddressedBlobStore(self._retained_blob_root)
        delegate = self._runtime_source_factory(
            adapter_id=adapter_id,
            source=dict(source),
            preserve=store.preserve,
            acquire_rate_limit=lambda _source_id: True,
            fixture_root=_route_fixture_root(route, adapter_id=adapter_id),
            http_transport=(
                _source_http_transport if adapter_id in {"gleif", "web-fetch"} else None
            ),
            approved_web_origins=_route_web_origins(route, adapter_id=adapter_id),
            max_response_bytes=_MAX_SOURCE_BYTES,
        )
        self._source_requests += 1
        return delegate.fetch(dict(request), dict(self._world_clock))

    def _select_route(self, task: Mapping[str, object]) -> Mapping[str, object]:
        forbidden = {
            "fixture_path",
            "http_transport",
            "lei",
            "locator",
            "mcp",
            "mcp_client",
            "resource",
            "url",
        }.intersection(task)
        if forbidden:
            raise ValueError("ResearchTask cannot select transport coordinates")
        source_keys = task.get("allowed_sources")
        if (
            not isinstance(source_keys, Sequence)
            or isinstance(source_keys, (str, bytes))
            or len(source_keys) != 1
            or not isinstance(source_keys[0], str)
        ):
            raise ValueError("ResearchTask must select exactly one configured Source")
        budget = task.get("budget")
        max_tool_calls = budget.get("max_tool_calls") if isinstance(budget, Mapping) else None
        if (
            isinstance(max_tool_calls, bool)
            or not isinstance(max_tool_calls, int)
            or max_tool_calls < 1
        ):
            raise ValueError("ResearchTask Source budget must permit one request")
        task_as_of = task.get("as_of")
        clock_as_of = self._world_clock.get("as_of")
        if (
            not isinstance(task_as_of, str)
            or not isinstance(clock_as_of, str)
            or clock_as_of[:10] != task_as_of
        ):
            raise ValueError("ResearchTask as_of must match the configured WorldClock")
        route = self._routes.get(source_keys[0])
        if route is None:
            raise ValueError("ResearchTask selected an unconfigured Source")
        return route


def create_research_source_composition(
    *,
    source_routes: Mapping[str, Mapping[str, object]],
    world_clock: Mapping[str, object],
    retained_blob_root: Path,
    max_source_requests: int,
    runtime_source_factory: _RuntimeSourceFactory,
) -> _SourceDelegate:
    """Compose the sole bounded ResearchTask-to-Source ingress operation."""

    return _ResearchSourceComposition(
        source_routes=source_routes,
        world_clock=world_clock,
        retained_blob_root=retained_blob_root,
        max_source_requests=max_source_requests,
        runtime_source_factory=runtime_source_factory,
    )


class _ClaimSetSigner:
    """Compatibility surface that never accepts a payload-selected key identity."""

    def __init__(
        self,
        *,
        delegate: _ClaimSetSignerDelegate,
        key_id: str,
    ) -> None:
        self._delegate = delegate
        self._key_id = key_id

    def publish(
        self,
        *,
        protected: Mapping[str, object],
        payload: bytes,
        entity_id: str,
        ordering_key: str,
    ) -> object:
        del entity_id, ordering_key
        payload_key_id = protected.get("key_id")
        if payload_key_id is not None and payload_key_id != self._key_id:
            raise RuntimeError("ClaimSet payload cannot select a different signing key")
        recorded_from = protected.get("recorded_from")
        if not isinstance(recorded_from, str) or not recorded_from.strip():
            raise RuntimeError("signed ClaimSet metadata requires an explicit recorded_from")
        decoded: object = json.loads(payload)
        if not isinstance(decoded, dict) or not all(isinstance(key, str) for key in decoded):
            raise RuntimeError("ClaimSet payload must be a JSON object")
        return self._delegate.sign(
            cast(dict[str, object], decoded),
            recorded_from=recorded_from,
        )

    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> object:
        return self._delegate.sign(payload, recorded_from=recorded_from)


class _GraphProjectionPort:
    """Lazy compatibility surface over the legacy graph runtime method names."""

    def __init__(
        self,
        endpoint: str,
        *,
        outbox: object,
        username: str,
        password: str,
    ) -> None:
        self._endpoint = endpoint
        self._outbox = outbox
        self._username = username
        self._password = password
        self._runtime: _GraphRuntimeDelegate | None = None

    def probe(self) -> None:
        self._get()

    def apply(self, event: object) -> None:
        del event
        self._get().apply_available()

    def apply_available(self) -> int:
        return self._get().apply_available()

    def rebuild_from_event_zero(self) -> int:
        return self._get().rebuild_from_event_zero()

    def close(self) -> None:
        if self._runtime is not None:
            self._runtime.close()

    def _get(self) -> _GraphRuntimeDelegate:
        if self._runtime is None:
            self._runtime = nodetrust_graph_projection.create_neo4j_runtime(
                uri=self._endpoint,
                username=self._username,
                password=self._password,
                database="neo4j",
                projection_name="nodetrust",
                outbox=self._outbox,
            )
        return self._runtime


def build_production_ports(config: ProductionConfig) -> Mapping[str, object]:
    """Build one immutable, exact capability set without opening external connections."""

    _probe_configured_roots(config)
    committer_verifier = _create_claimset_verifier(config) if config.role == "committer" else None
    common: dict[str, object] = {
        "checkpoint_store": _FilesystemCheckpointStore(config.operational_checkpoint_root),
    }
    mailbox: _ArtifactMailboxPort | None = None
    if config.role != "projector":
        mailbox = nodetrust_orchestration.create_routed_artifact_mailbox(
            capability=config.role,
            routes=tuple(
                nodetrust_orchestration.ArtifactMailboxRoute(
                    message_type=message_type,
                    producer_id=producer_id,
                    target_actor=target_actor,
                    root=config.mailbox_roots[route_id],
                )
                for route_id, message_type, producer_id, target_actor in _role_routes(config.role)
            ),
            max_artifact_bytes=_MAX_ARTIFACT_BYTES,
        )
    if config.role != "projector":
        if mailbox is None:
            raise AssertionError("mailbox role requires its canonical mailbox")
        common["mailbox"] = mailbox
    if config.role == "planner":
        planner_delegate = nodetrust_storage.create_planner_database_port(
            _required_database_url(config)
        )
        planner_database = _PlannerDatabasePort(planner_delegate)
        common.update(
            planner_database=planner_database,
            planning_model=_model(
                config,
                "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST",
                "planner",
            ),
        )
    elif config.role == "research-worker":
        if config.retained_blob_root is None:
            raise ValueError("research-worker requires its retained blob root")
        common.update(
            source=create_research_source_composition(
                source_routes=config.source_routes,
                world_clock=config.world_clock,
                retained_blob_root=config.retained_blob_root,
                max_source_requests=config.max_source_requests,
                runtime_source_factory=nodetrust_sources.create_runtime_source,
            ),
            extraction_model=_model(
                config, "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST", "extractor"
            ),
        )
    elif config.role == "claimset-signer":
        if config.signing_key_id is None or config.signing_key_path is None:
            raise ValueError("claimset-signer requires its configured signing key identity")
        signer = _create_claimset_signer(config)
        common["signer"] = (
            _ClaimSetSigner(delegate=signer, key_id=config.signing_key_id)
            if callable(getattr(signer, "sign", None))
            and not callable(getattr(signer, "publish", None))
            else signer
        )
    elif config.role == "committer":
        committer_delegate = nodetrust_storage.create_committer_database_port(
            _required_database_url(config)
        )
        committer_database = _CommitterDatabasePort(committer_delegate)
        common.update(
            committer_database=committer_database,
            judge_model=_model(config, "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST", "judge"),
            commit_functions=_CommitFunctionsPort(committer_delegate),
        )
    elif config.role == "projector":
        if config.graph_username is None or config.graph_password is None:
            raise ValueError("projector requires its configured graph credentials")
        projector_delegate = nodetrust_storage.create_projector_database_port(
            _required_database_url(config)
        )
        projector_database: object = (
            _ProjectorDatabasePort(projector_delegate)
            if callable(getattr(projector_delegate, "read_outbox", None))
            and not callable(getattr(projector_delegate, "read_after", None))
            else projector_delegate
        )
        graph_factory_parameters = inspect.signature(
            nodetrust_graph_projection.create_neo4j_runtime
        ).parameters
        if "driver_factory" in graph_factory_parameters:
            graph: object = _GraphProjectionPort(
                _endpoints(config, "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST")[0],
                outbox=projector_database,
                username=config.graph_username,
                password=config.graph_password,
            )
        else:
            graph = nodetrust_graph_projection.create_neo4j_runtime(
                uri=_endpoints(config, "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST")[0],
                username=config.graph_username,
                password=config.graph_password,
                database="neo4j",
                projection_name="nodetrust",
                outbox=projector_database,
            )
        common.update(
            projector_database=projector_database,
            graph=graph,
        )
    else:
        raise ValueError("unsupported production worker role")
    runner = _create_role_runner(
        config,
        mailbox=mailbox,
        committer_verifier=committer_verifier,
    )
    common["runner"] = runner
    runner.bind_runtime_ports(MappingProxyType(common))
    return MappingProxyType(common)


def _role_routes(role: str) -> tuple[tuple[str, str, str, str], ...]:
    contracts: Mapping[str, tuple[str, str, str]] = {
        "research-task": ("ResearchTask", "planner", "researcher"),
        "evidence-pack": ("EvidencePack", "researcher", "extractor"),
        "unsigned-claimset": (
            "ClaimSetPayload",
            "extractor",
            "claimset-signer",
        ),
        "signed-claimset": (
            "SignedClaimSetReference",
            "claimset-signer",
            "committer",
        ),
    }
    role_route_ids: Mapping[str, tuple[str, ...]] = {
        "planner": ("research-task",),
        "research-worker": (
            "research-task",
            "evidence-pack",
            "unsigned-claimset",
        ),
        "claimset-signer": ("unsigned-claimset", "signed-claimset"),
        "committer": ("signed-claimset",),
        "projector": (),
    }
    return tuple((route_id, *contracts[route_id]) for route_id in role_route_ids[role])


def _probe_configured_roots(config: ProductionConfig) -> None:
    try:
        _probe_writable_root(
            config.operational_checkpoint_root,
            label="operational checkpoint root",
        )
        for route_id, root in config.mailbox_roots.items():
            _probe_writable_root(root, label=f"{route_id} mailbox root")
    except RuntimeError as error:
        from .runtime import RuntimeStartupError

        raise RuntimeStartupError(str(error)) from error


def _probe_writable_root(root: Path, *, label: str) -> None:
    """Observe a mounted root's write capability without manufacturing it."""

    try:
        metadata = root.lstat()
        if stat.S_ISLNK(metadata.st_mode):
            raise RuntimeError(f"{label} cannot be symlinked")
        if not stat.S_ISDIR(metadata.st_mode):
            raise RuntimeError(f"{label} must be a pre-existing mounted directory")
        if metadata.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0:
            raise RuntimeError(f"{label} must be writable")
        descriptor, temporary_name = tempfile.mkstemp(prefix=".probe-", dir=root)
        os.close(descriptor)
        Path(temporary_name).unlink()
    except RuntimeError:
        raise
    except OSError:
        raise RuntimeError(f"{label} must be a writable pre-existing mount") from None


def _create_role_runner(
    config: ProductionConfig,
    *,
    mailbox: _ArtifactMailboxPort | None,
    committer_verifier: _VerifierDelegate | None,
) -> _RuntimeBindableRunner:
    if config.role == "planner":
        if mailbox is None:
            raise AssertionError("Planner requires an encapsulated outbound mailbox")
        return _PlannerRoleRunner(config=config, outbound=mailbox)
    if config.role == "research-worker":
        return _ResearchWorkerRoleRunner(config=config)
    if config.role == "claimset-signer":
        return _ClaimSetSignerRoleRunner(config=config)
    if config.role == "committer":
        if committer_verifier is None:
            raise AssertionError("Committer requires its configured ClaimSet verifier")
        return _CommitterRoleRunner(
            config=config,
            verifier=committer_verifier,
        )
    if config.role == "projector":
        return _ProjectorRoleRunner(config=config)
    raise ValueError("unsupported production worker role")


def _create_claimset_verifier(config: ProductionConfig) -> _VerifierDelegate:
    """Delegate frozen trust inputs to the orchestration-owned verifier factory."""

    if config.run_config_path is None or config.run_config_hash is None:
        raise ValueError("committer requires its frozen RunConfig identity")
    return nodetrust_orchestration.create_claimset_verifier(
        artifact_root=config.mailbox_roots["signed-claimset"],
        run_config_path=config.run_config_path,
        expected_config_hash=config.run_config_hash,
    )


def _create_claimset_signer(config: ProductionConfig) -> _ClaimSetSignerDelegate:
    if config.signing_key_id is None or config.signing_key_path is None:
        raise ValueError("claimset-signer requires its configured signing key identity")
    parameters = inspect.signature(nodetrust_orchestration.create_claimset_signer).parameters
    if "artifact_root" in parameters or "key_provider" in parameters:
        return nodetrust_orchestration.create_claimset_signer(
            artifact_root=config.mailbox_roots["signed-claimset"],
            key_provider="file",
            key_id=config.signing_key_id,
            private_key_path=config.signing_key_path,
        )
    return nodetrust_orchestration.create_claimset_signer(
        key_id=config.signing_key_id,
        private_key_path=config.signing_key_path,
    )


def _required_database_url(config: ProductionConfig) -> str:
    if config.database_url is None:
        raise ValueError(f"{config.role} requires its role-scoped database URL")
    return config.database_url


def _endpoints(config: ProductionConfig, key: str) -> tuple[str, ...]:
    values = config.endpoint_allowlists.get(key, ())
    if not values:
        raise ValueError(f"{config.role} requires {key}")
    return values


def _model(config: ProductionConfig, key: str, role: str) -> _AuthenticatedModelPort:
    endpoints = _endpoints(config, key)
    if config.run_config_path is None or config.run_config_hash is None:
        raise ValueError("model worker requires its frozen RunConfig identity")
    if config.model_credential is None:
        raise ValueError("model worker requires its role-scoped credential")
    runtime_binding_path = getattr(config, "runtime_binding_path", None)
    if runtime_binding_path is not None:
        if not isinstance(runtime_binding_path, Path):
            raise ValueError("runtime binding path is invalid")
        return create_runtime_bound_model_composition(
            run_config_path=config.run_config_path,
            expected_config_hash=config.run_config_hash,
            runtime_binding_path=runtime_binding_path,
            assignment_role=role,
            endpoint_allowlist=endpoints,
            credential=config.model_credential,
        )
    return create_authenticated_model_composition(
        run_config_path=config.run_config_path,
        expected_config_hash=config.run_config_hash,
        assignment_role=role,
        endpoint_allowlist=endpoints,
        credential=config.model_credential,
    )


def create_runtime_bound_model_composition(
    *,
    run_config_path: Path,
    expected_config_hash: str,
    runtime_binding_path: Path,
    assignment_role: str,
    endpoint_allowlist: Sequence[str],
    credential: str,
) -> _AuthenticatedModelPort:
    """Select CLI versus LiteLLM solely from one frozen CTR-039 binding."""

    binding = _read_runtime_binding(runtime_binding_path)
    if binding.get("config_hash") != expected_config_hash:
        raise ValueError("runtime binding does not belong to the selected RunConfig")
    if binding.get("role") != assignment_role:
        raise ValueError("runtime binding role does not match the process assignment")
    run_config = _read_verified_run_config(
        run_config_path=run_config_path,
        expected_config_hash=expected_config_hash,
    )
    assignments = run_config.get("model_assignments")
    if not isinstance(assignments, list):
        raise ValueError("selected RunConfig is invalid")
    selected = _verified_assignment_roster(assignments, role=assignment_role)
    expected_identity = (
        selected.get("provider"),
        selected.get("model"),
        selected.get("version"),
    )
    observed_identity = (
        binding.get("provider"),
        binding.get("model"),
        binding.get("model_version"),
    )
    if observed_identity != expected_identity:
        raise ValueError("runtime binding identity does not match the model assignment")
    raw_transport = binding.get("transport")
    if not isinstance(raw_transport, Mapping):
        raise ValueError("runtime binding transport is invalid")
    kind = raw_transport.get("kind")
    if kind == "litellm":
        return create_authenticated_model_composition(
            run_config_path=run_config_path,
            expected_config_hash=expected_config_hash,
            assignment_role=assignment_role,
            endpoint_allowlist=endpoint_allowlist,
            credential=credential,
        )
    # Operator-directed change (specs/006-local-release-candidate/evidence/blockers.md
    # 006-RH-022): Mistral's pooled credentials were exhausted/invalid (006-RH-013/014/015);
    # the operator directed the judge role onto the same subscription-CLI transport already
    # proven safe for the extractor (006-RH-017/019) rather than continuing to wait on a
    # third-party credential. `SubscriptionCLITransport` already runs the judge in a fresh
    # temp cwd outside the repository, a scrubbed environment carrying no database URL, and
    # rejects any observed tool event — the same isolation the extractor role has always
    # used. What it does not yet add is a container-network-level egress restriction
    # equivalent to the Committer's allowlisted-endpoint policy (ADR-0035): that remains a
    # separate compose/infrastructure step, not a change this function can make.
    if kind not in {"codex_cli", "claude_cli"} or assignment_role not in {"extractor", "judge"}:
        raise ValueError("subscription CLI binding is unsupported for this process role")
    delegate = nodetrust_models.ConfiguredModelPort(
        assignments=[selected],
        config_hash=expected_config_hash,
        transport=nodetrust_models.SubscriptionCLITransport(
            binding=binding,
            profile="local-experimental",
            # The schema implementation comes from the package that owns it, so the transport
            # stays free of a dependency that is not model policy.
            schema_validator=nodetrust_contracts_codegen.schema_validator(),
        ),
    )
    prompt_identity = selected.get("prompt")
    if not isinstance(prompt_identity, Mapping):
        raise ValueError("selected RunConfig prompt identity is invalid")
    return _AuthenticatedModelPort(
        role=assignment_role,
        delegate=delegate,
        provider=_required_text(selected.get("provider"), field_name="assignment provider"),
        model=_required_text(selected.get("model"), field_name="assignment model"),
        model_version=_required_text(
            selected.get("version"),
            field_name="assignment model version",
        ),
        prompt_identity=prompt_identity,
    )


def _read_runtime_binding(path: Path) -> dict[str, object]:
    try:
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise ValueError("runtime binding must be a retained regular file")
        if metadata.st_size > _MAX_RUN_CONFIG_BYTES:
            raise ValueError("runtime binding exceeds its byte bound")
        decoded: object = json.loads(path.read_bytes())
        validated = nodetrust_contracts.RuntimeBinding.model_validate(decoded)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("runtime binding is unreadable or invalid") from error
    return _contract_mapping(validated)


def create_authenticated_model_composition(
    *,
    run_config_path: Path,
    expected_config_hash: str,
    assignment_role: str,
    endpoint_allowlist: Sequence[str],
    credential: str,
) -> _AuthenticatedModelPort:
    """Bind one verified frozen assignment to one private role credential.

    The process chooses the only role it may use; the models package owns provider
    policy and LiteLLM owns provider transport.  No startup probe is permitted to
    create a completion or an alternative provider route.
    """

    _validate_authenticated_inputs(
        run_config_path=run_config_path,
        expected_config_hash=expected_config_hash,
        assignment_role=assignment_role,
        endpoint_allowlist=endpoint_allowlist,
        credential=credential,
    )
    config = _read_verified_run_config(
        run_config_path=run_config_path,
        expected_config_hash=expected_config_hash,
    )
    assignments = config["model_assignments"]
    if not isinstance(assignments, list):
        raise ValueError("selected RunConfig is invalid")
    selected = _verified_assignment_roster(assignments, role=assignment_role)
    endpoint = tuple(endpoint_allowlist)[0]
    adapter = nodetrust_models.AuthenticatedProviderAdapter(
        assignment=selected,
        endpoint_binding={
            "role": selected["role"],
            "provider": selected["provider"],
            "model": selected["model"],
            "version": selected["version"],
            "url": endpoint,
        },
        allowed_endpoints=tuple(endpoint_allowlist),
        credential={"role": assignment_role, "value": credential},
        config_hash=expected_config_hash,
        transport=nodetrust_models.LiteLLMTransport(),
    )
    prompt_identity = selected.get("prompt")
    if not isinstance(prompt_identity, Mapping):
        raise ValueError("selected RunConfig prompt identity is invalid")
    return _AuthenticatedModelPort(
        role=assignment_role,
        delegate=adapter,
        provider=_required_text(selected.get("provider"), field_name="assignment provider"),
        model=_required_text(selected.get("model"), field_name="assignment model"),
        model_version=_required_text(
            selected.get("version"),
            field_name="assignment model version",
        ),
        prompt_identity=prompt_identity,
    )


def _validate_authenticated_inputs(
    *,
    run_config_path: Path,
    expected_config_hash: str,
    assignment_role: str,
    endpoint_allowlist: Sequence[str],
    credential: str,
) -> None:
    if (
        not isinstance(run_config_path, Path)
        or not isinstance(expected_config_hash, str)
        or _SHA256_HEX.fullmatch(expected_config_hash) is None
        or assignment_role not in _MODEL_ASSIGNMENT_ROLES
        or not isinstance(credential, str)
        or not credential.strip()
        or credential != credential.strip()
    ):
        raise ValueError("authenticated model configuration is invalid")
    if isinstance(endpoint_allowlist, (str, bytes, bytearray)):
        raise ValueError("authenticated model endpoint allowlist is invalid")
    endpoints = tuple(endpoint_allowlist)
    if len(endpoints) != 1 or not all(
        isinstance(endpoint, str) and endpoint == endpoint.strip() for endpoint in endpoints
    ):
        raise ValueError("authenticated model endpoint allowlist is invalid")
    parsed = urlsplit(endpoints[0])
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError("authenticated model endpoint allowlist is invalid")


def _read_verified_run_config(
    *,
    run_config_path: Path,
    expected_config_hash: str,
) -> dict[str, object]:
    try:
        metadata = run_config_path.lstat()
        if run_config_path.is_symlink() or not run_config_path.is_file():
            raise ValueError
        if metadata.st_size > _MAX_RUN_CONFIG_BYTES:
            raise ValueError
        raw: object = json.loads(run_config_path.read_bytes())
        if not isinstance(raw, dict) or not all(isinstance(key, str) for key in raw):
            raise ValueError
        config = cast(dict[str, object], raw)
        declared_hash = config.get("config_hash")
        if not isinstance(declared_hash, str) or _SHA256_HEX.fullmatch(declared_hash) is None:
            raise ValueError
        canonical = dict(config)
        canonical.pop("config_hash")
        observed_hash = hashlib.sha256(
            nodetrust_orchestration.canonicalize_rfc8785(cast(object, canonical))
        ).hexdigest()
        if not (
            hmac.compare_digest(declared_hash, expected_config_hash)
            and hmac.compare_digest(observed_hash, expected_config_hash)
        ):
            raise ValueError
        nodetrust_contracts.RunConfig.model_validate(config)
        return config
    except Exception as error:
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise
        raise ValueError("selected RunConfig is invalid") from None


def _verified_assignment_roster(
    assignments: list[object],
    *,
    role: str,
) -> dict[str, object]:
    typed: list[dict[str, object]] = []
    for assignment in assignments:
        if not isinstance(assignment, dict) or not all(isinstance(key, str) for key in assignment):
            raise ValueError("selected RunConfig is invalid")
        typed.append(cast(dict[str, object], assignment))
    roles = [assignment.get("role") for assignment in typed]
    if len(typed) != len(_REQUIRED_MODEL_ROLES) or set(roles) != _REQUIRED_MODEL_ROLES:
        raise ValueError("selected RunConfig is invalid")
    extractor = next(assignment for assignment in typed if assignment["role"] == "extractor")
    judge = next(assignment for assignment in typed if assignment["role"] == "judge")
    if extractor.get("provider") == judge.get("provider"):
        raise ValueError("selected RunConfig is invalid")
    selected = next(assignment for assignment in typed if assignment["role"] == role)
    return dict(selected)


def _probe_http_endpoint(endpoint: str) -> None:
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or parsed.hostname is None:
        raise RuntimeError("runtime HTTP endpoints must use absolute HTTPS URLs")
    request = urllib.request.Request(endpoint, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=5, context=ssl.create_default_context()):
            return
    except urllib.error.HTTPError as error:
        if error.code < 500:
            return
        raise


def _https_origin(endpoint: str) -> str:
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Source endpoints must use absolute credential-free HTTPS URLs")
    port = parsed.port
    authority = parsed.hostname if port in {None, 443} else f"{parsed.hostname}:{port}"
    return f"https://{authority}"


def _require_retained_blob_root(root: Path) -> None:
    try:
        metadata = root.lstat()
    except OSError:
        raise ValueError("retained blob root must be a pre-existing regular directory") from None
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise ValueError("retained blob root must be a pre-existing regular directory")
    if metadata.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0:
        raise ValueError("retained blob root must be writable")


def _route_fixture_root(route: Mapping[str, object], *, adapter_id: str) -> Path | None:
    value = route.get("fixture_root")
    if adapter_id != "synthetic":
        if value is not None:
            raise ValueError("only the synthetic Source route may configure fixture_root")
        return None
    if not isinstance(value, Path):
        raise ValueError("synthetic Source route requires a fixture_root")
    return value


def _route_web_origins(
    route: Mapping[str, object],
    *,
    adapter_id: str,
) -> tuple[str, ...]:
    configured = route.get("approved_web_origins", ())
    if adapter_id != "web-fetch":
        if configured:
            raise ValueError("only web-fetch Source routes may configure approved origins")
        return ()
    if (
        not isinstance(configured, Sequence)
        or isinstance(configured, (str, bytes))
        or not configured
        or any(not isinstance(value, str) for value in configured)
    ):
        raise ValueError("web-fetch Source route requires approved HTTPS origins")
    origins = tuple(_https_origin(value) for value in configured)
    if len(origins) != len(set(origins)):
        raise ValueError("web-fetch Source origins must be unique")
    request = route.get("request")
    locator = request.get("locator") if isinstance(request, Mapping) else None
    if not isinstance(locator, str) or _https_origin(locator) not in origins:
        raise ValueError("web-fetch locator must match one approved configured origin")
    return origins


def _source_http_transport(
    locator: str,
    *,
    headers: Mapping[str, str],
    max_response_bytes: int,
) -> Mapping[str, object]:
    request = urllib.request.Request(locator, headers=dict(headers), method="GET")
    with urllib.request.urlopen(
        request, timeout=30, context=ssl.create_default_context()
    ) as response:
        content = response.read(max_response_bytes + 1)
        content_type = response.headers.get_content_type()
        charset = response.headers.get_content_charset()
        return {
            "status_code": response.status,
            "content": content,
            "media_type": content_type,
            "charset": charset,
            "published_at_unknown_reason": (
                "The configured web response supplied no publication timestamp."
            ),
        }


__all__ = [
    "build_production_ports",
    "create_authenticated_model_composition",
    "create_research_source_composition",
    "create_runtime_bound_model_composition",
]
