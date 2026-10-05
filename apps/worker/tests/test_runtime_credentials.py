"""T309 acceptance for role-scoped production credentials.

The worker selects a fixed process and delegates construction to public package
factories.  Secret material must be validated at configuration time, remain local
to its owning role, and never become diagnostic or payload-controlled data.
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest

_RUN_CONFIG_PATH = (
    Path(__file__).resolve().parents[3] / "experiments/configs/m1-synthetic.json"
)
_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
_MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"

_SIGNING_KEY_ID = "claimset-2026-09"
_GRAPH_URI = "bolt://neo4j.private.test:7687"
_GRAPH_USERNAME = "projector-user-secret"
_GRAPH_PASSWORD = "graph-password-secret"
_PROJECTOR_DATABASE_PASSWORD = "database-password-secret"
_PROJECTOR_DATABASE_URL = (
    f"postgresql://nodetrust_projector:{_PROJECTOR_DATABASE_PASSWORD}@db/nodetrust"
)
_RAW_PRIVATE_KEY = b"private-key-secret".ljust(32, b"!")
_DER_ED25519_PKCS8_KEY = bytes.fromhex("302e020100300506032b657004220420") + (b"d" * 32)
_NON_ED25519_PKCS8_PEM = b"""-----BEGIN PRIVATE KEY-----
MIGHAgEAMBMGByqGSM49AgEGCCqGSM49AwEHBG0wawIBAQQgrtrA9Dhl/8TStdsy
RaOoPVi1NBVq41XES8fxp+PGsPOhRANCAASaxnnntnfH8PlsCrpps1b+UOAQUVw9
/V9XalMBHq529MX55SmIWsESezETeFvIwsjY79L8pBSxV5zC/ttbPUDX
-----END PRIVATE KEY-----
"""
_ENCRYPTED_ED25519_PKCS8_PEM = b"""-----BEGIN ENCRYPTED PRIVATE KEY-----
MIGjMF8GCSqGSIb3DQEFDTBSMDEGCSqGSIb3DQEFDDAkBBBqv+RgDicOA83BVrKh
jkzkAgIIADAMBggqhkiG9w0CCQUAMB0GCWCGSAFlAwQBKgQQWurvhrULjSoyUZsA
hAh/vARAXjQWjPomkU1vtPOWRSiXHS2/kqP/ls5zjfOXY6IXD9XQL/0az+prPpPZ
e9GjVcNCpoFnW9oQNOVkvgnj3nfK0g==
-----END ENCRYPTED PRIVATE KEY-----
"""

_SIGNER_CAPABILITIES = frozenset({"mailbox", "checkpoint_store", "runner", "signer"})
_PROJECTOR_CAPABILITIES = frozenset(
    {"checkpoint_store", "runner", "projector_database", "graph"}
)
_ROLES = ("planner", "research-worker", "claimset-signer", "committer", "projector")
_CREDENTIAL_OWNERS = {
    "NODETRUST_PLANNER_API_KEY": "planner",
    "NODETRUST_EXTRACTOR_API_KEY": "research-worker",
    "NODETRUST_JUDGE_API_KEY": "committer",
    "NODETRUST_SIGNING_KEY_ID": "claimset-signer",
    "NODETRUST_SIGNING_KEY_PATH": "claimset-signer",
    "NODETRUST_GRAPH_USERNAME": "projector",
    "NODETRUST_GRAPH_PASSWORD": "projector",
}
_UNOWNED_CREDENTIAL_CASES = tuple(
    (credential, role)
    for credential, owner in _CREDENTIAL_OWNERS.items()
    for role in _ROLES
    if role != owner
)


class _RuntimeConfig(Protocol):
    role: str
    signing_key_id: str | None
    signing_key_path: Path | None
    graph_username: str | None
    graph_password: str | None


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]

    def build_production_ports(self, config: _RuntimeConfig) -> Mapping[str, object]: ...


def test_t309_role_config_retains_credentials_without_rendering_secrets(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    signer = _parse_accepted_config(
        surface,
        _accepted_environment(
            tmp_path / "signer-mailbox",
            role="claimset-signer",
            signing_key=ed25519_signing_key,
        ),
        role="claimset-signer",
    )
    projector = _parse_accepted_config(
        surface,
        _accepted_environment(
            tmp_path / "projector-mailbox",
            role="projector",
            signing_key=ed25519_signing_key,
        ),
        role="projector",
    )

    assert signer.signing_key_id == _SIGNING_KEY_ID
    assert signer.signing_key_path == ed25519_signing_key
    assert projector.graph_username == _GRAPH_USERNAME
    assert projector.graph_password == _GRAPH_PASSWORD

    signer_rendering = f"{signer!s} {signer!r}"
    projector_rendering = f"{projector!s} {projector!r}"
    _assert_not_rendered(signer_rendering, str(ed25519_signing_key), label="private key path")
    _assert_not_rendered(signer_rendering, "BEGIN PRIVATE KEY", label="private key material")
    for secret in (
        _GRAPH_USERNAME,
        _GRAPH_PASSWORD,
        _PROJECTOR_DATABASE_PASSWORD,
        _PROJECTOR_DATABASE_URL,
    ):
        _assert_not_rendered(projector_rendering, secret, label="projector credential")


@pytest.mark.parametrize(
    "key_id",
    (None, "", " \t\n ", "k" * 129),
    ids=("missing", "empty", "blank", "over-128-characters"),
)
def test_t309_signer_rejects_missing_blank_or_oversized_key_ids(
    key_id: str | None,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ = _accepted_environment(
        tmp_path / "mailbox",
        role="claimset-signer",
        signing_key=ed25519_signing_key,
    )
    if key_id is None:
        environ.pop("NODETRUST_SIGNING_KEY_ID")
    else:
        environ["NODETRUST_SIGNING_KEY_ID"] = key_id

    with pytest.raises(surface.RuntimeConfigurationError, match="key"):
        surface.RuntimeConfig.from_env(environ)


def test_t309_signer_accepts_a_128_character_key_id(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ = _accepted_environment(
        tmp_path / "mailbox",
        role="claimset-signer",
        signing_key=ed25519_signing_key,
    )
    expected_key_id = "k" * 128
    environ["NODETRUST_SIGNING_KEY_ID"] = expected_key_id

    config = _parse_accepted_config(surface, environ, role="claimset-signer")

    _assert_equal_without_rendering(
        config.signing_key_id,
        expected_key_id,
        label="signing key id",
    )


@pytest.mark.parametrize(
    "case_name",
    (
        "raw-32-byte-key",
        "der-ed25519-pkcs8",
        "non-ed25519-pkcs8",
        "encrypted-ed25519-pkcs8",
    ),
    ids=(
        "raw-32-byte-key",
        "der-ed25519-pkcs8",
        "non-ed25519-pkcs8",
        "encrypted-ed25519-pkcs8",
    ),
)
def test_t309_signer_rejects_unusable_private_key_material_without_echoing_it(
    case_name: str,
    tmp_path: Path,
) -> None:
    surface = _surface()
    key_path = tmp_path / "private-key-path-secret.pem"
    key_path.write_bytes(
        {
            "raw-32-byte-key": _RAW_PRIVATE_KEY,
            "der-ed25519-pkcs8": _DER_ED25519_PKCS8_KEY,
            "non-ed25519-pkcs8": _NON_ED25519_PKCS8_PEM,
            "encrypted-ed25519-pkcs8": _ENCRYPTED_ED25519_PKCS8_PEM,
        }[case_name]
    )

    try:
        surface.RuntimeConfig.from_env(
            _accepted_environment(
                tmp_path / "mailbox",
                role="claimset-signer",
                signing_key=key_path,
            )
        )
    except surface.RuntimeConfigurationError as error:
        message = str(error)
    else:
        pytest.fail(f"T309 accepted {case_name}", pytrace=False)

    _assert_not_rendered(message, str(key_path), label="private key path")
    _assert_not_rendered(message, _RAW_PRIVATE_KEY.decode("ascii"), label="private key material")
    _assert_not_rendered(message, "BEGIN PRIVATE KEY", label="private key material")
    _assert_not_rendered(message, "BEGIN ENCRYPTED PRIVATE KEY", label="private key material")


def test_t309_signer_rejects_a_symlinked_private_key(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    key_link = tmp_path / "private-key-link-secret.pem"
    key_link.symlink_to(ed25519_signing_key)

    with pytest.raises(surface.RuntimeConfigurationError) as raised:
        surface.RuntimeConfig.from_env(
            _accepted_environment(
                tmp_path / "mailbox",
                role="claimset-signer",
                signing_key=key_link,
            )
        )

    message = str(raised.value)
    _assert_not_rendered(message, str(key_link), label="private key path")
    _assert_not_rendered(message, str(ed25519_signing_key), label="private key target")


@pytest.mark.parametrize(
    ("credential", "replacement"),
    (
        ("NODETRUST_GRAPH_USERNAME", None),
        ("NODETRUST_GRAPH_USERNAME", ""),
        ("NODETRUST_GRAPH_USERNAME", " \t "),
        ("NODETRUST_GRAPH_PASSWORD", None),
        ("NODETRUST_GRAPH_PASSWORD", ""),
        ("NODETRUST_GRAPH_PASSWORD", " \t "),
    ),
    ids=(
        "username-missing",
        "username-empty",
        "username-blank",
        "password-missing",
        "password-empty",
        "password-blank",
    ),
)
def test_t309_projector_rejects_missing_or_blank_graph_credentials_without_leaking_secrets(
    credential: str,
    replacement: str | None,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ = _accepted_environment(
        tmp_path / "mailbox",
        role="projector",
        signing_key=ed25519_signing_key,
    )
    if replacement is None:
        environ.pop(credential)
    else:
        environ[credential] = replacement

    try:
        surface.RuntimeConfig.from_env(environ)
    except surface.RuntimeConfigurationError as error:
        message = str(error)
    else:
        pytest.fail(f"T309 accepted a projector with invalid {credential}", pytrace=False)

    for secret in (
        _GRAPH_USERNAME,
        _GRAPH_PASSWORD,
        _PROJECTOR_DATABASE_PASSWORD,
        _PROJECTOR_DATABASE_URL,
    ):
        _assert_not_rendered(message, secret, label="projector credential")


@pytest.mark.parametrize(("credential", "role"), _UNOWNED_CREDENTIAL_CASES)
def test_t309_credentials_are_rejected_by_every_unowned_role(
    credential: str,
    role: str,
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    environ = _accepted_environment(
        tmp_path / role,
        role=role,
        signing_key=ed25519_signing_key,
    )
    injected_value = {
        "NODETRUST_PLANNER_API_KEY": "foreign-planner-api-key-secret",
        "NODETRUST_EXTRACTOR_API_KEY": "foreign-extractor-api-key-secret",
        "NODETRUST_JUDGE_API_KEY": "foreign-judge-api-key-secret",
        "NODETRUST_SIGNING_KEY_ID": "foreign-key-id",
        "NODETRUST_SIGNING_KEY_PATH": str(ed25519_signing_key),
        "NODETRUST_GRAPH_USERNAME": "foreign-graph-user-secret",
        "NODETRUST_GRAPH_PASSWORD": "foreign-graph-password-secret",
    }[credential]
    environ[credential] = injected_value

    try:
        surface.RuntimeConfig.from_env(environ)
    except surface.RuntimeConfigurationError as error:
        message = str(error)
    else:
        pytest.fail(
            f"T309 allowed {credential} in the unowned {role} role",
            pytrace=False,
        )

    _assert_not_rendered(message, injected_value, label="unowned credential")


def test_t309_signer_delegates_the_frozen_key_identity_to_the_public_factory(
    tmp_path: Path,
    ed25519_signing_key: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surface = _surface()
    orchestration = import_module("nodetrust_orchestration")
    assert callable(getattr(orchestration, "create_claimset_signer", None))
    signer = object()
    calls: list[tuple[str, Path]] = []

    def create_claimset_signer(*, key_id: str, private_key_path: Path) -> object:
        calls.append((key_id, private_key_path))
        return signer

    monkeypatch.setattr(orchestration, "create_claimset_signer", create_claimset_signer)
    environ = _accepted_environment(
        tmp_path / "mailbox",
        role="claimset-signer",
        signing_key=ed25519_signing_key,
    )
    config = _parse_accepted_config(surface, environ, role="claimset-signer")
    environ["NODETRUST_SIGNING_KEY_ID"] = "payload-selected-key"
    environ["NODETRUST_SIGNING_KEY_PATH"] = str(tmp_path / "payload-selected.pem")

    ports = surface.build_production_ports(config)

    if len(calls) != 1:
        pytest.fail("T309 signer factory was not called exactly once", pytrace=False)
    _assert_equal_without_rendering(calls[0][0], _SIGNING_KEY_ID, label="signing key id")
    _assert_equal_without_rendering(
        calls[0][1],
        ed25519_signing_key,
        label="signing key path",
    )
    assert ports["signer"] is signer
    assert frozenset(ports) == _SIGNER_CAPABILITIES


def test_t334_arc_003_projector_delegates_frozen_credentials_and_its_database_outbox(
    tmp_path: Path,
    ed25519_signing_key: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    surface = _surface()
    storage = import_module("nodetrust_storage")
    graph_projection = import_module("nodetrust_graph_projection")
    assert callable(getattr(storage, "create_projector_database_port", None))
    assert callable(getattr(graph_projection, "create_neo4j_runtime", None))
    projector_database = object()
    graph = object()
    graph_calls: list[dict[str, object]] = []

    def create_projector_database_port(*args: object, **kwargs: object) -> object:
        del args, kwargs
        return projector_database

    def create_neo4j_runtime(
        *,
        uri: str,
        username: str,
        password: str,
        database: str,
        projection_name: str,
        outbox: object,
    ) -> object:
        graph_calls.append(
            {
                "uri": uri,
                "username": username,
                "password": password,
                "database": database,
                "projection_name": projection_name,
                "outbox": outbox,
            }
        )
        return graph

    monkeypatch.setattr(
        storage,
        "create_projector_database_port",
        create_projector_database_port,
    )
    monkeypatch.setattr(graph_projection, "create_neo4j_runtime", create_neo4j_runtime)
    environ = _accepted_environment(
        tmp_path / "mailbox",
        role="projector",
        signing_key=ed25519_signing_key,
    )
    config = _parse_accepted_config(surface, environ, role="projector")
    environ["NODETRUST_GRAPH_ENDPOINT_ALLOWLIST"] = "bolt://payload-selected.test:7687"
    environ["NODETRUST_GRAPH_USERNAME"] = "payload-selected-user"
    environ["NODETRUST_GRAPH_PASSWORD"] = "payload-selected-password"

    ports = surface.build_production_ports(config)

    if len(graph_calls) != 1:
        pytest.fail("T309 graph factory was not called exactly once", pytrace=False)
    graph_call = graph_calls[0]
    _assert_equal_without_rendering(graph_call["uri"], _GRAPH_URI, label="graph URI")
    _assert_equal_without_rendering(
        graph_call["username"],
        _GRAPH_USERNAME,
        label="graph username",
    )
    _assert_equal_without_rendering(
        graph_call["password"],
        _GRAPH_PASSWORD,
        label="graph password",
    )
    _assert_equal_without_rendering(graph_call["database"], "neo4j", label="graph database")
    _assert_equal_without_rendering(
        graph_call["projection_name"],
        "nodetrust",
        label="graph projection name",
    )
    assert graph_call["outbox"] is projector_database
    assert ports["projector_database"] is projector_database
    assert ports["graph"] is graph
    assert frozenset(ports) == _PROJECTOR_CAPABILITIES


def _accepted_environment(
    mailbox_root: Path,
    *,
    role: str,
    signing_key: Path,
) -> dict[str, str]:
    environ = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": "entity-acme",
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environ.update(_typed_root_environment(mailbox_root, role=role))
    role_environment: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": "postgresql://nodetrust_planner@db/nodetrust",
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": "https://planner-model.internal/v1",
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
            "NODETRUST_SIGNING_KEY_ID": _SIGNING_KEY_ID,
            "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
        },
        "committer": {
            "NODETRUST_COMMITTER_DATABASE_URL": "postgresql://nodetrust_committer@db/nodetrust",
            "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": "https://judge-model.internal/v1",
            "NODETRUST_RUN_CONFIG_PATH": str(_RUN_CONFIG_PATH),
            "NODETRUST_RUN_CONFIG_HASH": _MODEL_RUN_CONFIG_HASH,
            "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
        },
        "projector": {
            "NODETRUST_PROJECTOR_DATABASE_URL": _PROJECTOR_DATABASE_URL,
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": _GRAPH_URI,
            "NODETRUST_GRAPH_USERNAME": _GRAPH_USERNAME,
            "NODETRUST_GRAPH_PASSWORD": _GRAPH_PASSWORD,
        },
    }
    environ.update(role_environment[role])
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


def _parse_accepted_config(
    surface: _RuntimeSurface,
    environ: Mapping[str, str],
    *,
    role: str,
) -> _RuntimeConfig:
    config: _RuntimeConfig | None = None
    try:
        config = surface.RuntimeConfig.from_env(environ)
    except surface.RuntimeConfigurationError:
        pass
    if config is None:
        pytest.fail(f"T309 valid {role} credentials were rejected", pytrace=False)
    return config


def _assert_not_rendered(rendering: str, secret: str, *, label: str) -> None:
    if secret in rendering:
        pytest.fail(f"T309 diagnostics exposed {label}", pytrace=False)


def _assert_equal_without_rendering(actual: object, expected: object, *, label: str) -> None:
    if actual != expected:
        pytest.fail(f"T309 public factory received the wrong {label}", pytrace=False)


def _surface() -> _RuntimeSurface:
    module: ModuleType = import_module("nodetrust_worker.runtime")
    required = (
        "RuntimeConfig",
        "RuntimeConfigurationError",
        "build_production_ports",
    )
    missing = [name for name in required if not hasattr(module, name)]
    assert missing == [], "T309 worker credential surface is missing: " + ", ".join(missing)
    return cast(_RuntimeSurface, module)
