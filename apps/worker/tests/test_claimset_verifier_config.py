"""T339 acceptance for the deployed Committer verifier trust boundary."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import FrozenInstanceError
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
RUN_CONFIG_PATH = REPOSITORY_ROOT / "experiments" / "configs" / "m1-synthetic.json"
RUN_CONFIG_HASH = "1204ecea8b070478d03862658e56c81cb257f6517b54411e0f4a4911d6cc1f0f"
MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
RUN_CONFIG_HASH_FIELDS = (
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
KEY_ID = "producer-signing-key-rfc8032-1"
PRIVATE_SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
RUN_ID = "00000000-0000-0000-0000-000000000101"
ENTITY_ID = "00000000-0000-0000-0000-000000000103"
CLAIMSET_ID = "00000000-0000-0000-0000-000000000104"

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
type JsonObject = dict[str, JsonValue]


class _RuntimeConfig(Protocol):
    role: str
    run_config_path: Path | None
    run_config_hash: str | None


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _ComposedRuntime(Protocol):
    ports: Mapping[str, object]


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]

    def build_production_ports(self, config: _RuntimeConfig) -> Mapping[str, object]: ...

    def compose_production_runtime(self, config: _RuntimeConfig) -> _ComposedRuntime: ...

    def compose_runtime(
        self,
        config: _RuntimeConfig,
        ports: Mapping[str, object],
    ) -> _ComposedRuntime: ...

    def run_once(self, runtime: _ComposedRuntime) -> Mapping[str, object] | None: ...


class _ArtifactReference(Protocol):
    artifact_address: str


class _MailboxReference(Protocol):
    artifact_id: str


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
    ) -> _MailboxReference: ...

    def claim_next(self, *, target_actor: str, owner_id: str) -> object | None: ...

    def release(self, lease: object, *, owner_id: str) -> None: ...


class _Signer(Protocol):
    def sign(
        self,
        payload: Mapping[str, object],
        *,
        recorded_from: str,
    ) -> _ArtifactReference: ...


class _Verifier(Protocol):
    def verify(self, artifact_address: str) -> object: ...


class _Contract(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


class _ContractFactory(Protocol):
    def model_validate(self, value: Mapping[str, object]) -> _Contract: ...


class _ProbePort:
    database_role = "nodetrust_committer"
    security_definer = True
    direct_fact_dml = False

    def __init__(self) -> None:
        self.probes = 0
        self.committed: list[object] = []
        self.model_calls: list[str] = []

    def probe(self) -> None:
        self.probes += 1

    def commit_claimset(self, batch: object) -> Mapping[str, object]:
        self.committed.append(batch)
        return {"state": "committed", "fact_ids": []}

    def commit(self, batch: object) -> Mapping[str, object]:
        return self.commit_claimset(batch)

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

    def complete(self, *, role: str, prompt: str, schema: type[object]) -> object:
        del prompt, schema
        self.model_calls.append(role)
        raise AssertionError("signature rejection must happen before the judge model")


class _VerifierSentinel:
    def verify(self, artifact_address: str) -> object:
        raise AssertionError(f"unexpected verification of {artifact_address}")


def test_t339_committer_freezes_and_redacts_exact_run_config_identity(
    tmp_path: Path,
) -> None:
    surface = _surface()
    environ = _committer_environment(tmp_path / "mailbox")

    config = surface.RuntimeConfig.from_env(environ)

    assert getattr(config, "run_config_path", None) == RUN_CONFIG_PATH
    assert getattr(config, "run_config_hash", None) == MODEL_RUN_CONFIG_HASH
    rendering = f"{config!s} {config!r}"
    assert str(RUN_CONFIG_PATH) not in rendering
    assert MODEL_RUN_CONFIG_HASH not in rendering

    environ["NODETRUST_RUN_CONFIG_PATH"] = str(tmp_path / "payload-selected.json")
    environ["NODETRUST_RUN_CONFIG_HASH"] = "0" * 64
    assert config.run_config_path == RUN_CONFIG_PATH
    assert config.run_config_hash == MODEL_RUN_CONFIG_HASH

    with pytest.raises((AttributeError, FrozenInstanceError)):
        setattr(config, "run_config_hash", "1" * 64)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("NODETRUST_RUN_CONFIG_PATH", None),
        ("NODETRUST_RUN_CONFIG_PATH", ""),
        ("NODETRUST_RUN_CONFIG_PATH", " \t "),
        ("NODETRUST_RUN_CONFIG_PATH", f" {RUN_CONFIG_PATH}"),
        ("NODETRUST_RUN_CONFIG_PATH", f"{RUN_CONFIG_PATH}\n"),
        ("NODETRUST_RUN_CONFIG_HASH", None),
        ("NODETRUST_RUN_CONFIG_HASH", ""),
        ("NODETRUST_RUN_CONFIG_HASH", f" {RUN_CONFIG_HASH}"),
        ("NODETRUST_RUN_CONFIG_HASH", f"{RUN_CONFIG_HASH}\n"),
        ("NODETRUST_RUN_CONFIG_HASH", RUN_CONFIG_HASH.upper()),
        ("NODETRUST_RUN_CONFIG_HASH", f"sha256:{RUN_CONFIG_HASH}"),
        ("NODETRUST_RUN_CONFIG_HASH", "a" * 63),
        ("NODETRUST_RUN_CONFIG_HASH", "g" * 64),
    ),
    ids=(
        "missing-path",
        "empty-path",
        "blank-path",
        "leading-whitespace-path",
        "trailing-newline-path",
        "missing-hash",
        "empty-hash",
        "leading-whitespace-hash",
        "trailing-newline-hash",
        "uppercase-hash",
        "prefixed-hash",
        "short-hash",
        "non-hex-hash",
    ),
)
def test_t339_committer_rejects_missing_or_noncanonical_config_identity(
    tmp_path: Path,
    field: str,
    value: str | None,
) -> None:
    surface = _surface()
    environ = _committer_environment(tmp_path / "mailbox")
    if value is None:
        environ.pop(field)
    else:
        environ[field] = value

    with pytest.raises(surface.RuntimeConfigurationError) as raised:
        surface.RuntimeConfig.from_env(environ)

    diagnostic = f"{raised.value!s} {raised.value!r}"
    assert str(RUN_CONFIG_PATH) not in diagnostic
    assert RUN_CONFIG_HASH not in diagnostic


def test_t339_run_config_capability_is_accepted_only_for_model_using_roles(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    for role in ("planner", "research-worker"):
        environ = _role_environment(
            tmp_path / role,
            role=role,
            signing_key=ed25519_signing_key,
        )
        config = surface.RuntimeConfig.from_env(environ)
        assert getattr(config, "run_config_path", "missing") == RUN_CONFIG_PATH
        assert getattr(config, "run_config_hash", "missing") == MODEL_RUN_CONFIG_HASH

    for role in ("claimset-signer", "projector"):
        environ = _role_environment(
            tmp_path / role,
            role=role,
            signing_key=ed25519_signing_key,
        )
        config = surface.RuntimeConfig.from_env(environ)
        assert getattr(config, "run_config_path", "missing") is None
        assert getattr(config, "run_config_hash", "missing") is None

        for injected in (
            {"NODETRUST_RUN_CONFIG_PATH": str(RUN_CONFIG_PATH)},
            {"NODETRUST_RUN_CONFIG_HASH": RUN_CONFIG_HASH},
            {
                "NODETRUST_RUN_CONFIG_PATH": str(RUN_CONFIG_PATH),
                "NODETRUST_RUN_CONFIG_HASH": RUN_CONFIG_HASH,
            },
        ):
            with pytest.raises(surface.RuntimeConfigurationError):
                surface.RuntimeConfig.from_env({**environ, **injected})


def test_t339_explicit_mapping_cannot_fall_back_to_ambient_run_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surface = _surface()
    monkeypatch.setenv("NODETRUST_RUN_CONFIG_PATH", str(RUN_CONFIG_PATH))
    monkeypatch.setenv("NODETRUST_RUN_CONFIG_HASH", RUN_CONFIG_HASH)
    environ = _committer_environment(tmp_path / "mailbox")
    environ.pop("NODETRUST_RUN_CONFIG_PATH")
    environ.pop("NODETRUST_RUN_CONFIG_HASH")

    with pytest.raises(surface.RuntimeConfigurationError):
        surface.RuntimeConfig.from_env(environ)


@pytest.mark.parametrize(
    "case",
    ("missing-file", "directory", "invalid-json", "missing-manifest", "invalid-manifest"),
)
def test_t339_invalid_run_config_rejects_before_database_or_model_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    surface = _surface()
    config_path, config_hash = _invalid_run_config(tmp_path, case)
    config = surface.RuntimeConfig.from_env(
        _committer_environment(
            tmp_path / "mailbox",
            run_config_path=config_path,
            run_config_hash=config_hash,
        )
    )
    database = _ProbePort()
    model = _ProbePort()
    _replace_committer_dependencies(monkeypatch, database=database, model=model)

    error = _expect_composition_rejection(lambda: surface.build_production_ports(config))

    assert type(error) not in {Exception, OSError, RuntimeError, ValueError}
    assert database.probes == 0
    assert model.probes == 0
    diagnostic = f"{error!s} {error!r}"
    assert str(config_path) not in diagnostic
    assert config_hash not in diagnostic


def test_t339_committer_delegates_only_frozen_inputs_to_public_verifier_factory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surface = _surface()
    mailbox_root = tmp_path / "mailbox"
    environ = _committer_environment(mailbox_root)
    config = surface.RuntimeConfig.from_env(environ)
    database = _ProbePort()
    model = _ProbePort()
    _replace_committer_dependencies(monkeypatch, database=database, model=model)
    orchestration = import_module("nodetrust_orchestration")
    calls: list[dict[str, object]] = []
    sentinel = _VerifierSentinel()

    def create_claimset_verifier(**kwargs: object) -> _Verifier:
        calls.append(dict(kwargs))
        return sentinel

    def forbidden_low_level_constructor(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise AssertionError("worker must not construct ClaimSetVerifier internals")

    monkeypatch.setattr(orchestration, "create_claimset_verifier", create_claimset_verifier)
    monkeypatch.setattr(orchestration, "ClaimSetVerifier", forbidden_low_level_constructor)
    environ["NODETRUST_RUN_CONFIG_PATH"] = str(tmp_path / "payload-selected.json")
    environ["NODETRUST_RUN_CONFIG_HASH"] = "0" * 64

    surface.build_production_ports(config)

    assert calls == [
        {
            "artifact_root": mailbox_root / "signed-claimsets",
            "run_config_path": RUN_CONFIG_PATH,
            "expected_config_hash": MODEL_RUN_CONFIG_HASH,
        }
    ]


def test_t339_worker_has_no_private_crypto_parser_or_manifest_seam() -> None:
    module_spec = find_spec("nodetrust_worker.production_ports")
    assert module_spec is not None and module_spec.origin is not None
    tree = ast.parse(Path(module_spec.origin).read_text(encoding="utf-8"))
    imported_roots = {
        alias.name.partition(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported_roots.update(
        node.module.partition(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    )
    symbols = {
        node.id if isinstance(node, ast.Name) else node.attr
        for node in ast.walk(tree)
        if isinstance(node, (ast.Name, ast.Attribute))
    }

    assert imported_roots.isdisjoint({"cryptography", "rfc8785"})
    assert "create_claimset_verifier" in symbols
    assert symbols.isdisjoint(
        {
            "ClaimSetVerifier",
            "key_manifest",
            "parse_json_strict",
            "project_claimset_semantics",
            "verify_ed25519",
        }
    )


def test_t339_real_signature_rejection_releases_lease_and_never_commits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surface = _surface()
    mailbox_root = tmp_path / "mailbox"
    tampered_address = _tampered_signed_claimset(mailbox_root / "signed-claimsets", tmp_path)
    database = _ProbePort()
    model = _ProbePort()
    _replace_committer_dependencies(monkeypatch, database=database, model=model)
    orchestration = import_module("nodetrust_orchestration")
    real_factory = cast(object, getattr(orchestration, "create_claimset_verifier"))
    factory_calls: list[dict[str, object]] = []

    def observed_factory(**kwargs: object) -> _Verifier:
        factory_calls.append(dict(kwargs))
        factory = cast(Callable[..., _Verifier], real_factory)
        return factory(**kwargs)

    monkeypatch.setattr(orchestration, "create_claimset_verifier", observed_factory)
    config = surface.RuntimeConfig.from_env(_committer_environment(mailbox_root))
    ports = dict(surface.build_production_ports(config))
    ports["judge_model"] = model
    mailbox = cast(_Mailbox, ports["mailbox"])
    reference_payload = _canonicalize({"artifact_address": tampered_address})
    with pytest.raises(getattr(orchestration, "MailboxError")):
        mailbox.publish(
            message_type="SignedClaimSetReference",
            payload=reference_payload,
            producer_id="claimset-signer",
            target_actor="committer",
            entity_id=ENTITY_ID,
            ordering_key="001-forbidden-committer-publish",
        )
    reference = _signed_claimset_publisher(mailbox_root).publish(
        message_type="SignedClaimSetReference",
        payload=reference_payload,
        producer_id="claimset-signer",
        target_actor="committer",
        entity_id=ENTITY_ID,
        ordering_key="001-tampered-signature",
    )
    runtime = surface.compose_runtime(config, ports)

    result = surface.run_once(runtime)

    assert factory_calls == [
        {
            "artifact_root": mailbox_root / "signed-claimsets",
            "run_config_path": RUN_CONFIG_PATH,
            "expected_config_hash": MODEL_RUN_CONFIG_HASH,
        }
    ]
    assert result is not None
    assert result.get("state") == "partial"
    assert "claimset-verification-failed" in cast(Sequence[str], result.get("failure_codes", ()))
    owner_id = "verification-retry-observer"
    released = mailbox.claim_next(target_actor="committer", owner_id=owner_id)
    assert released is not None
    assert getattr(released, "artifact_id") == reference.artifact_id
    mailbox.release(released, owner_id=owner_id)
    assert database.committed == []
    assert model.model_calls == []


def _surface() -> _RuntimeSurface:
    module: ModuleType = import_module("nodetrust_worker.runtime")
    required = (
        "RuntimeConfig",
        "RuntimeConfigurationError",
        "build_production_ports",
        "compose_production_runtime",
        "compose_runtime",
        "run_once",
    )
    missing = [name for name in required if not hasattr(module, name)]
    assert missing == [], "T339 worker runtime surface is missing: " + ", ".join(missing)
    return cast(_RuntimeSurface, module)


def _committer_environment(
    mailbox_root: Path,
    *,
    run_config_path: Path = RUN_CONFIG_PATH,
    run_config_hash: str = MODEL_RUN_CONFIG_HASH,
) -> dict[str, str]:
    environment = {
        "NODETRUST_WORKER_ROLE": "committer",
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": ENTITY_ID,
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
        "NODETRUST_COMMITTER_DATABASE_URL": "postgresql://nodetrust_committer@db/nodetrust",
        "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": "https://judge-model.internal/v1",
        "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
        "NODETRUST_RUN_CONFIG_PATH": str(run_config_path),
        "NODETRUST_RUN_CONFIG_HASH": run_config_hash,
    }
    environment.update(_typed_root_environment(mailbox_root, role="committer"))
    return environment


def _role_environment(
    mailbox_root: Path,
    *,
    role: str,
    signing_key: Path,
) -> dict[str, str]:
    environ = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": ENTITY_ID,
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environ.update(_typed_root_environment(mailbox_root, role=role))
    if role == "research-worker":
        retained_blob_root = mailbox_root / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environ["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    additions: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": "postgresql://nodetrust_planner@db/nodetrust",
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": "https://planner-model.internal/v1",
            "NODETRUST_RUN_CONFIG_PATH": str(RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": MODEL_RUN_CONFIG_HASH,
            "NODETRUST_PLANNER_API_KEY": "planner-api-key-for-t452",
        },
        "research-worker": {
            "NODETRUST_SOURCE_ENDPOINT_ALLOWLIST": "https://source.internal/v1",
            "NODETRUST_EXTRACTION_MODEL_ENDPOINT_ALLOWLIST": (
                "https://extractor-model.internal/v1"
            ),
            "NODETRUST_RUN_CONFIG_PATH": str(RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": MODEL_RUN_CONFIG_HASH,
            "NODETRUST_EXTRACTOR_API_KEY": "extractor-api-key-for-t452",
        },
        "claimset-signer": {
            "NODETRUST_SIGNING_KEY_ID": KEY_ID,
            "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
        },
        "projector": {
            "NODETRUST_PROJECTOR_DATABASE_URL": "postgresql://nodetrust_projector@db/nodetrust",
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j.internal:7687",
            "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
            "NODETRUST_GRAPH_PASSWORD": "projection-secret",
        },
    }
    environ.update(additions[role])
    return environ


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
    paths = {
        "research-task": mailbox_root / "research-task",
        "evidence-pack": mailbox_root / "evidence-pack",
        "unsigned-claimset": mailbox_root / "unsigned-claimset",
        "signed-claimset": mailbox_root / "signed-claimsets",
    }
    configured = {
        variables[root_name]: paths[root_name] for root_name in root_names[role]
    }
    configured["NODETRUST_OPERATIONAL_CHECKPOINT_ROOT"] = (
        mailbox_root / "operational-checkpoint"
    )
    for path in configured.values():
        path.mkdir(parents=True, exist_ok=True)
    return {name: str(path) for name, path in configured.items()}


def _signed_claimset_publisher(mailbox_root: Path) -> _Mailbox:
    orchestration = import_module("nodetrust_orchestration")
    unsigned_root = mailbox_root / "unsigned-claimset"
    signed_root = mailbox_root / "signed-claimsets"
    unsigned_root.mkdir(parents=True, exist_ok=True)
    signed_root.mkdir(parents=True, exist_ok=True)
    route_factory = getattr(orchestration, "ArtifactMailboxRoute")
    routes = (
        route_factory(
            message_type="ClaimSetPayload",
            producer_id="extractor",
            target_actor="claimset-signer",
            root=unsigned_root,
        ),
        route_factory(
            message_type="SignedClaimSetReference",
            producer_id="claimset-signer",
            target_actor="committer",
            root=signed_root,
        ),
    )
    factory = cast(
        Callable[..., _Mailbox],
        getattr(orchestration, "create_routed_artifact_mailbox"),
    )
    return factory(
        capability="claimset-signer",
        routes=routes,
        max_artifact_bytes=16 * 1024 * 1024,
    )


def _replace_committer_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    *,
    database: _ProbePort,
    model: _ProbePort,
) -> None:
    storage = import_module("nodetrust_storage")
    models = import_module("nodetrust_models")
    monkeypatch.setattr(
        storage,
        "create_committer_database_port",
        lambda *args, **kwargs: database,
    )
    monkeypatch.setattr(models, "ConfiguredModelPort", lambda **kwargs: model)


def _expect_composition_rejection(call: Callable[[], object]) -> Exception:
    try:
        call()
    except Exception as error:
        return error
    pytest.fail("T339 invalid RunConfig reached dependency probing", pytrace=False)


def _load_run_config() -> JsonObject:
    value: object = json.loads(RUN_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _canonicalize(value: Mapping[str, object]) -> bytes:
    orchestration = import_module("nodetrust_orchestration")
    operation = cast(
        Callable[[object], bytes],
        getattr(orchestration, "canonicalize_rfc8785"),
    )
    return operation(value)


def _config_hash(config: JsonObject) -> str:
    projection = {field: config[field] for field in RUN_CONFIG_HASH_FIELDS}
    return hashlib.sha256(_canonicalize(projection)).hexdigest()


def _invalid_run_config(tmp_path: Path, case: str) -> tuple[Path, str]:
    path = tmp_path / f"{case}.json"
    if case == "missing-file":
        return path, RUN_CONFIG_HASH
    if case == "directory":
        path.mkdir()
        return path, RUN_CONFIG_HASH
    if case == "invalid-json":
        path.write_text("{not-json", encoding="utf-8")
        return path, RUN_CONFIG_HASH

    config = _load_run_config()
    orchestration = cast(JsonObject, config["orchestration"])
    if case == "missing-manifest":
        del orchestration["claimset_key_manifest"]
    else:
        manifest = cast(JsonObject, orchestration["claimset_key_manifest"])
        keys = cast(list[JsonValue], manifest["keys"])
        key = cast(JsonObject, keys[0])
        key["public_key"] = "not-an-ed25519-public-key"
    digest = _config_hash(config)
    config["config_hash"] = digest
    path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
    return path, digest


def _write_private_key(path: Path) -> None:
    private_key = Ed25519PrivateKey.from_private_bytes(PRIVATE_SEED)
    path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )


def _tampered_signed_claimset(artifact_root: Path, tmp_path: Path) -> str:
    orchestration = import_module("nodetrust_orchestration")
    private_key_path = tmp_path / "signer.pem"
    _write_private_key(private_key_path)
    signer_factory = cast(
        Callable[..., _Signer],
        getattr(orchestration, "create_claimset_signer"),
    )
    signer = signer_factory(
        artifact_root=artifact_root,
        key_provider="file",
        key_id=KEY_ID,
        private_key_path=private_key_path,
    )
    claimset_factory = cast(
        _ContractFactory,
        getattr(import_module("nodetrust_contracts"), "ClaimSetPayload"),
    )
    payload = claimset_factory.model_validate(
        {
            "as_of": "2026-09-08",
            "claims": [],
            "claimset_id": CLAIMSET_ID,
            "document_versions": [],
            "evidence": [],
            "producer_config_hash": RUN_CONFIG_HASH,
            "producer_id": "extractor",
            "run_id": RUN_ID,
        }
    ).model_dump(mode="json")
    reference = signer.sign(payload, recorded_from="2026-09-08T10:11:12Z")
    source = artifact_root / reference.artifact_address
    envelope_value: object = json.loads((source / "envelope.json").read_bytes())
    assert isinstance(envelope_value, dict)
    envelope = cast(JsonObject, envelope_value)
    encoded_signature = cast(str, envelope["signature"])
    signature = bytearray(base64.urlsafe_b64decode(encoded_signature + "=="))
    signature[-1] ^= 1
    envelope["signature"] = base64.urlsafe_b64encode(signature).rstrip(b"=").decode()
    envelope_bytes = _canonicalize(cast(Mapping[str, object], envelope))
    tampered_address = f"sha256:{hashlib.sha256(envelope_bytes).hexdigest()}"
    destination = artifact_root / tampered_address
    destination.mkdir()
    (destination / "envelope.json").write_bytes(envelope_bytes)
    (destination / "payload.json").write_bytes((source / "payload.json").read_bytes())
    return tampered_address
