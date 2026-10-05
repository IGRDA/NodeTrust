"""INV-061 acceptance for the Committer's restricted model-egress proxy."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import FrozenInstanceError
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
RUN_CONFIG_PATH = REPOSITORY_ROOT / "experiments" / "configs" / "m1-synthetic.json"
RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
MODEL_RUN_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
ENTITY_ID = "00000000-0000-0000-0000-000000000103"
JUDGE_ENDPOINT = "https://judge-model.internal/v1"
RESTRICTED_PROXY = "http://model-egress-proxy:8080"

_DECLARATION = "NODETRUST_RESTRICTED_MODEL_PROXY_URL"
_MANDATORY_PROXY_KEYS = (_DECLARATION, "HTTP_PROXY", "HTTPS_PROXY")
_ALL_PROXY_CAPABILITIES = (
    _DECLARATION,
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "all_proxy",
)
_NONCANONICAL_PROXY_KEYS = (
    "PROXY",
    "MODEL_PROXY_URL",
    "NODETRUST_MODEL_PROXY_URL",
    "proxy_url",
    "nodetrust_restricted_model_proxy_url",
    "NODETRUST_restricted_MODEL_PROXY_URL",
)
_NON_COMMITTER_ROLES = (
    "planner",
    "research-worker",
    "claimset-signer",
    "projector",
)
_ALLOWED_NO_PROXY_TOKENS = frozenset({"postgres", "127.0.0.1", "localhost"})


class _RuntimeConfig(Protocol):
    role: str
    egress_allowlist: Sequence[str]
    restricted_model_proxy_url: str | None


class _RuntimeConfigFactory(Protocol):
    def from_env(self, environ: Mapping[str, str]) -> _RuntimeConfig: ...


class _RuntimeSurface(Protocol):
    RuntimeConfig: _RuntimeConfigFactory
    RuntimeConfigurationError: type[Exception]


def test_t341_committer_can_run_without_the_optional_proxy_block(tmp_path: Path) -> None:
    config = _surface().RuntimeConfig.from_env(_committer_environment(tmp_path))

    assert config.role == "committer"
    assert config.restricted_model_proxy_url is None
    assert tuple(config.egress_allowlist) == (JUDGE_ENDPOINT,)


@pytest.mark.parametrize(
    "no_proxy",
    (
        None,
        "",
        "postgres",
        "127.0.0.1",
        "localhost",
        "postgres,127.0.0.1",
        "postgres,localhost",
        "127.0.0.1,localhost",
        "postgres,127.0.0.1,localhost",
        "localhost,postgres,127.0.0.1",
    ),
    ids=(
        "absent",
        "empty",
        "postgres",
        "loopback",
        "localhost",
        "postgres-loopback",
        "postgres-localhost",
        "loopback-localhost",
        "all",
        "all-reordered",
    ),
)
def test_t341_committer_accepts_only_the_bounded_proxy_route(
    tmp_path: Path,
    no_proxy: str | None,
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(_canonical_proxy_block(no_proxy=no_proxy))

    config = _surface().RuntimeConfig.from_env(environ)

    assert config.restricted_model_proxy_url == RESTRICTED_PROXY
    assert tuple(config.egress_allowlist) == (JUDGE_ENDPOINT,)


def test_t341_proxy_identity_is_frozen_and_redacted(tmp_path: Path) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(_canonical_proxy_block(no_proxy="postgres,localhost"))
    config = _surface().RuntimeConfig.from_env(environ)

    rendering = f"{config!s} {config!r}"
    assert RESTRICTED_PROXY not in rendering
    assert "model-egress-proxy" not in rendering

    environ[_DECLARATION] = "http://payload-selected.invalid:9999"
    environ["HTTP_PROXY"] = environ[_DECLARATION]
    environ["HTTPS_PROXY"] = environ[_DECLARATION]
    assert config.restricted_model_proxy_url == RESTRICTED_PROXY

    with pytest.raises((AttributeError, FrozenInstanceError)):
        setattr(config, "restricted_model_proxy_url", None)


@pytest.mark.parametrize(
    "partial_block",
    (
        {_DECLARATION: RESTRICTED_PROXY},
        {"HTTP_PROXY": RESTRICTED_PROXY},
        {"HTTPS_PROXY": RESTRICTED_PROXY},
        {"NO_PROXY": "postgres"},
        {"NO_PROXY": ""},
        {_DECLARATION: RESTRICTED_PROXY, "HTTP_PROXY": RESTRICTED_PROXY},
        {_DECLARATION: RESTRICTED_PROXY, "HTTPS_PROXY": RESTRICTED_PROXY},
        {"HTTP_PROXY": RESTRICTED_PROXY, "HTTPS_PROXY": RESTRICTED_PROXY},
    ),
    ids=(
        "declaration-only",
        "http-only",
        "https-only",
        "bypass-only",
        "empty-bypass-only",
        "missing-https",
        "missing-http",
        "missing-declaration",
    ),
)
def test_t341_committer_rejects_every_partial_proxy_block(
    tmp_path: Path,
    partial_block: Mapping[str, str],
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(partial_block)

    with pytest.raises(_surface().RuntimeConfigurationError):
        _surface().RuntimeConfig.from_env(environ)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        (_DECLARATION, ""),
        ("HTTP_PROXY", ""),
        ("HTTPS_PROXY", ""),
        (_DECLARATION, " http://model-egress-proxy:8080"),
        ("HTTP_PROXY", "http://model-egress-proxy:8080 "),
        ("HTTPS_PROXY", "http://MODEL-EGRESS-PROXY:8080"),
        (_DECLARATION, "http://model-egress-proxy:8081"),
        ("HTTP_PROXY", "http://other-proxy:8080"),
        ("HTTPS_PROXY", "https://model-egress-proxy:8080"),
    ),
    ids=(
        "empty-declaration",
        "empty-http",
        "empty-https",
        "leading-space",
        "trailing-space",
        "changed-host-case",
        "declaration-mismatch",
        "http-mismatch",
        "https-mismatch",
    ),
)
def test_t341_proxy_declaration_and_transport_must_match_exactly(
    tmp_path: Path,
    field: str,
    value: str,
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(_canonical_proxy_block())
    environ[field] = value

    with pytest.raises(_surface().RuntimeConfigurationError):
        _surface().RuntimeConfig.from_env(environ)


@pytest.mark.parametrize(
    "origin",
    (
        "https://model-egress-proxy:8080",
        "http://other-proxy:8080",
        "http://model-egress-proxy:80",
        "http://model-egress-proxy:8080/",
        "http://model-egress-proxy:8080/model",
        "http://model-egress-proxy:8080?route=judge",
        "http://model-egress-proxy:8080#judge",
        "http://user@model-egress-proxy:8080",
        "http://user:secret@model-egress-proxy:8080",
    ),
    ids=(
        "https-scheme",
        "alternate-host",
        "alternate-port",
        "trailing-slash",
        "path",
        "query",
        "fragment",
        "userinfo",
        "credentials",
    ),
)
def test_t341_even_matching_transports_reject_noncanonical_proxy_origins(
    tmp_path: Path,
    origin: str,
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update({key: origin for key in _MANDATORY_PROXY_KEYS})

    with pytest.raises(_surface().RuntimeConfigurationError):
        _surface().RuntimeConfig.from_env(environ)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("ALL_PROXY", RESTRICTED_PROXY),
        ("all_proxy", RESTRICTED_PROXY),
        ("http_proxy", RESTRICTED_PROXY),
        ("https_proxy", RESTRICTED_PROXY),
        ("no_proxy", "postgres"),
    ),
)
def test_t341_committer_rejects_generic_or_lowercase_proxy_capabilities(
    tmp_path: Path,
    field: str,
    value: str,
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(_canonical_proxy_block())
    environ[field] = value

    with pytest.raises(_surface().RuntimeConfigurationError):
        _surface().RuntimeConfig.from_env(environ)


@pytest.mark.parametrize("capability", _NONCANONICAL_PROXY_KEYS)
@pytest.mark.parametrize(
    "value",
    ("http://proxy-user:proxy-password@alias-route.invalid:9090", ""),
    ids=("populated", "empty"),
)
def test_t341_committer_rejects_noncanonical_proxy_capability_names(
    tmp_path: Path,
    capability: str,
    value: str,
) -> None:
    surface = _surface()
    environ = {**_committer_environment(tmp_path), capability: value}

    with pytest.raises(surface.RuntimeConfigurationError) as raised:
        surface.RuntimeConfig.from_env(environ)

    diagnostic = f"{raised.value!s} {raised.value!r}"
    for secret in ("proxy-user", "proxy-password", "alias-route.invalid"):
        assert secret not in diagnostic


@pytest.mark.parametrize(
    "no_proxy",
    (
        "*",
        ".internal",
        "10.0.0.0/8",
        "postgres:5432",
        "judge-model.internal",
        "metadata.service.internal",
        "postgres,postgres",
        "localhost,localhost",
        "postgres,127.0.0.1,localhost,postgres",
        "postgres,,localhost",
        ",postgres",
        "postgres,",
        " ",
    ),
    ids=(
        "wildcard",
        "domain-suffix",
        "cidr",
        "port",
        "judge-bypass",
        "arbitrary-host",
        "duplicate-postgres",
        "duplicate-localhost",
        "duplicate-in-full-set",
        "empty-middle-token",
        "empty-leading-token",
        "empty-trailing-token",
        "whitespace",
    ),
)
def test_t341_no_proxy_is_only_a_unique_bounded_subset(
    tmp_path: Path,
    no_proxy: str,
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(_canonical_proxy_block(no_proxy=no_proxy))

    with pytest.raises(_surface().RuntimeConfigurationError):
        _surface().RuntimeConfig.from_env(environ)


@settings(max_examples=40, deadline=None)
@given(
    bypass=st.text(
        alphabet="abcdefghijklmnopqrstuvwxyz0123456789.-",
        min_size=1,
        max_size=32,
    ).filter(lambda value: value not in _ALLOWED_NO_PROXY_TOKENS)
)
def test_t341_arbitrary_no_proxy_bypass_is_rejected(bypass: str) -> None:
    environ = _committer_environment(Path("/tmp/nodetrust-t341-mailbox"))
    environ.update(_canonical_proxy_block(no_proxy=bypass))

    with pytest.raises(_surface().RuntimeConfigurationError):
        _surface().RuntimeConfig.from_env(environ)


def test_t341_each_non_committer_baseline_is_valid_without_proxy_capability(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()

    for role in _NON_COMMITTER_ROLES:
        config = surface.RuntimeConfig.from_env(
            _non_committer_environment(
                tmp_path / role,
                role=role,
                signing_key=ed25519_signing_key,
            )
        )
        assert config.role == role
        assert config.restricted_model_proxy_url is None


@pytest.mark.parametrize("role", _NON_COMMITTER_ROLES)
def test_t341_non_committer_rejects_every_proxy_capability(
    tmp_path: Path,
    ed25519_signing_key: Path,
    role: str,
) -> None:
    surface = _surface()
    baseline = _non_committer_environment(
        tmp_path,
        role=role,
        signing_key=ed25519_signing_key,
    )
    for capability in _ALL_PROXY_CAPABILITIES:
        for value in (_capability_value(capability), ""):
            with pytest.raises(surface.RuntimeConfigurationError):
                surface.RuntimeConfig.from_env({**baseline, capability: value})


def test_t341_non_committer_rejects_noncanonical_proxy_capability_names(
    tmp_path: Path,
    ed25519_signing_key: Path,
) -> None:
    surface = _surface()
    baseline = _non_committer_environment(
        tmp_path,
        role="planner",
        signing_key=ed25519_signing_key,
    )
    for capability in _NONCANONICAL_PROXY_KEYS:
        for value in ("http://private-alias.invalid:9090", ""):
            with pytest.raises(surface.RuntimeConfigurationError) as raised:
                surface.RuntimeConfig.from_env({**baseline, capability: value})
            assert "private-alias.invalid" not in f"{raised.value!s} {raised.value!r}"


@pytest.mark.parametrize(
    ("overrides", "secrets"),
    (
        (
            {"HTTP_PROXY": "http://proxy-user:proxy-password@untrusted.invalid:8080"},
            ("proxy-user", "proxy-password", "untrusted.invalid"),
        ),
        (
            {"NO_PROXY": "private-bypass-token.internal"},
            ("private-bypass-token.internal",),
        ),
    ),
    ids=("transport-credentials", "bypass-host"),
)
def test_t341_configuration_errors_do_not_disclose_proxy_values(
    tmp_path: Path,
    overrides: Mapping[str, str],
    secrets: Sequence[str],
) -> None:
    environ = _committer_environment(tmp_path)
    environ.update(_canonical_proxy_block())
    environ.update(overrides)

    with pytest.raises(_surface().RuntimeConfigurationError) as raised:
        _surface().RuntimeConfig.from_env(environ)

    diagnostic = f"{raised.value!s} {raised.value!r}"
    for secret in secrets:
        assert secret not in diagnostic


def _committer_environment(mailbox_root: Path) -> dict[str, str]:
    return {
        **_base_environment(mailbox_root, role="committer"),
        "NODETRUST_COMMITTER_DATABASE_URL": ("postgresql://nodetrust_committer@db/nodetrust"),
        "NODETRUST_JUDGE_MODEL_ENDPOINT_ALLOWLIST": JUDGE_ENDPOINT,
        "NODETRUST_RUN_CONFIG_PATH": str(RUN_CONFIG_PATH),
        "NODETRUST_RUN_CONFIG_HASH": MODEL_RUN_CONFIG_HASH,
        "NODETRUST_JUDGE_API_KEY": "judge-api-key-for-t452",
    }


def _non_committer_environment(
    mailbox_root: Path,
    *,
    role: str,
    signing_key: Path,
) -> dict[str, str]:
    additions: Mapping[str, Mapping[str, str]] = {
        "planner": {
            "NODETRUST_PLANNER_DATABASE_URL": ("postgresql://nodetrust_planner@db/nodetrust"),
            "NODETRUST_PLANNING_MODEL_ENDPOINT_ALLOWLIST": ("https://planner-model.internal/v1"),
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
            "NODETRUST_SIGNING_KEY_ID": "producer-signing-key-rfc8032-1",
            "NODETRUST_SIGNING_KEY_PATH": str(signing_key),
        },
        "projector": {
            "NODETRUST_PROJECTOR_DATABASE_URL": ("postgresql://nodetrust_projector@db/nodetrust"),
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST": "bolt://neo4j.internal:7687",
            "NODETRUST_GRAPH_USERNAME": "nodetrust_projector",
            "NODETRUST_GRAPH_PASSWORD": "projection-secret",
        },
    }
    return {**_base_environment(mailbox_root, role=role), **additions[role]}


def _base_environment(mailbox_root: Path, *, role: str) -> dict[str, str]:
    environment = {
        "NODETRUST_WORKER_ROLE": role,
        "NODETRUST_WORKER_MODE": "once",
        "NODETRUST_ENTITY_ID": ENTITY_ID,
        "NODETRUST_AS_OF": "2026-09-08",
        "NODETRUST_WORKER_POLL_SECONDS": "0",
    }
    environment.update(_typed_root_environment(mailbox_root, role=role))
    if role == "research-worker":
        retained_blob_root = mailbox_root / "retained-blobs"
        retained_blob_root.mkdir(parents=True, exist_ok=True)
        environment["NODETRUST_RETAINED_BLOB_ROOT"] = str(retained_blob_root)
    return environment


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


def _canonical_proxy_block(*, no_proxy: str | None = None) -> dict[str, str]:
    block = {key: RESTRICTED_PROXY for key in _MANDATORY_PROXY_KEYS}
    if no_proxy is not None:
        block["NO_PROXY"] = no_proxy
    return block


def _capability_value(capability: str) -> str:
    if capability in {"NO_PROXY", "no_proxy"}:
        return "postgres"
    return RESTRICTED_PROXY


def _surface() -> _RuntimeSurface:
    module: ModuleType = import_module("nodetrust_worker.runtime")
    required = ("RuntimeConfig", "RuntimeConfigurationError")
    missing = [name for name in required if not hasattr(module, name)]
    assert missing == [], "T341 worker runtime surface is missing: " + ", ".join(missing)
    return cast(_RuntimeSurface, module)
