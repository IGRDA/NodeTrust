"""BEH-037/CON-003 RED: concrete MIL-1 adapters behind the Source port."""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable, Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast
from uuid import NAMESPACE_URL, uuid5

import pytest

JsonObject = dict[str, object]

GLEIF_LEI = "5493001KJTIIGC8Y1R12"
GLEIF_BASE_URL = "https://api.gleif.org/api/v1/lei-records"
AS_OF = "2026-09-08T12:00:00Z"

FORBIDDEN_FACTORY_PARAMETERS = frozenset(
    {
        "connection",
        "cursor",
        "database",
        "db",
        "mcp",
        "mcp_client",
        "session",
    }
)
FORBIDDEN_RUNTIME_ADAPTERS = (
    "opensanctions",
    "companylens",
    "financial-crime-screening-mcp",
    "prelinked-ownership-graph",
    "sanctions-evasion-network-mcp",
)
FORBIDDEN_KNOWLEDGE_FIELDS = frozenset(
    {
        "claim",
        "claims",
        "control_percentage",
        "evidence",
        "fact",
        "facts",
        "ownership_percentage",
        "predicate",
        "relationship_ended_at",
    }
)


class _SourcePort(Protocol):
    def fetch(
        self,
        request: Mapping[str, object],
        world_clock: Mapping[str, object],
    ) -> object: ...


class _HttpTransport(Protocol):
    def __call__(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        max_response_bytes: int,
    ) -> Mapping[str, object]: ...


class _RuntimeSourceFactory(Protocol):
    def __call__(
        self,
        *,
        adapter_id: str,
        source: Mapping[str, object],
        preserve: Callable[[str, bytes], str],
        acquire_rate_limit: Callable[[str], bool],
        fixture_root: Path | None = None,
        http_transport: _HttpTransport | None = None,
        approved_web_origins: Collection[str] = (),
        max_response_bytes: int = 1_048_576,
    ) -> _SourcePort: ...


class _SourceRefusalView(Protocol):
    reason: object
    detail: str


@dataclass(frozen=True, slots=True)
class _HttpCall:
    url: str
    headers: Mapping[str, str]
    max_response_bytes: int


@dataclass(slots=True)
class _RecordingTransport:
    outcomes: list[Mapping[str, object] | BaseException]
    calls: list[_HttpCall] = field(default_factory=list)

    def __call__(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        max_response_bytes: int,
    ) -> Mapping[str, object]:
        self.calls.append(
            _HttpCall(
                url=url,
                headers=dict(headers),
                max_response_bytes=max_response_bytes,
            )
        )
        if not self.outcomes:
            raise AssertionError("unexpected HTTP transport call")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return deepcopy(outcome)


@dataclass(slots=True)
class _Preserver:
    blobs: dict[str, bytes] = field(default_factory=dict)

    def __call__(self, content_digest: str, content: bytes) -> str:
        blob_ref = f"blob:{content_digest}"
        existing = self.blobs.get(blob_ref)
        if existing is not None and existing != content:
            raise AssertionError("a content address cannot be rebound to different bytes")
        self.blobs[blob_ref] = content
        return blob_ref


def _public_module() -> ModuleType:
    return importlib.import_module("nodetrust_sources")


def _runtime_factory_or_none() -> _RuntimeSourceFactory | None:
    candidate = getattr(_public_module(), "create_runtime_source", None)
    if not callable(candidate):
        return None
    return cast(_RuntimeSourceFactory, candidate)


def _runtime_factory() -> _RuntimeSourceFactory:
    factory = _runtime_factory_or_none()
    if factory is None:
        pytest.skip("dependent behavior awaits the public create_runtime_source boundary")
    return factory


def _source_refusal_type() -> type[Exception]:
    candidate = getattr(_public_module(), "SourceRefusal", None)
    assert isinstance(candidate, type) and issubclass(candidate, Exception)
    return candidate


def _source_entry(adapter_id: str) -> JsonObject:
    source_id = str(uuid5(NAMESPACE_URL, f"https://nodetrust.test/runtime-source/{adapter_id}"))
    return {
        "source_id": source_id,
        "source_key": f"m1-{adapter_id}",
        "source_version": 1,
        "name": f"MIL-1 {adapter_id}",
        "adapter": {
            "adapter_id": adapter_id,
            "adapter_version": "1.0.0",
            "transport": "file" if adapter_id == "synthetic" else "https",
        },
        "eligibility": {
            "source_class": "primary",
            "producer_use": "evidence",
            "policy_version": "m1-runtime-policy-v1",
            "reason": "Approved public MIL-1 source.",
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": "https://example.test/terms",
            },
            "licence": {
                "state": "known",
                "identifier": "CC0-1.0" if adapter_id == "gleif" else "PUBLIC-WEB-QUOTE",
                "name": "CC0 1.0" if adapter_id == "gleif" else "Public web citation terms",
                "terms_url": "https://example.test/licence",
                "redistribution": "permitted" if adapter_id == "gleif" else "citation_only",
                "retention": "project_lifetime",
                "attribution_required": adapter_id != "gleif",
                "unknown_reason": None,
            },
            "robots": {
                "state": "respected",
                "checked_at": "2026-09-08T08:00:00Z",
                "user_agent": "NodeTrust-test/1.0",
                "unknown_reason": None,
            },
            "terms": {
                "status": "accepted",
                "url": "https://example.test/terms",
                "version": "2026-09-01",
                "reviewed_at": "2026-09-08T08:00:00Z",
                "unknown_reason": None,
            },
        },
        "validity": {
            "valid_from": "2026-09-01T00:00:00Z",
            "valid_to": None,
        },
        "status": {"state": "active", "reason": None},
    }


def _clock(
    *,
    mode: str = "replay",
    as_of: str = AS_OF,
) -> dict[str, object]:
    return {"mode": mode, "as_of": as_of}


def _request_id(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"https://nodetrust.test/runtime-request/{label}"))


def _http_response(
    content: bytes,
    *,
    published_at: str | None = "2026-09-08T10:00:00Z",
    status_code: int = 200,
    media_type: str = "application/json",
) -> JsonObject:
    return {
        "status_code": status_code,
        "content": content,
        "published_at": published_at,
        "published_at_unknown_reason": (
            "The public response supplied no publication timestamp."
            if published_at is None
            else None
        ),
        "valid_from": "2026-09-08",
        "valid_to": None,
        "media_type": media_type,
        "charset": "utf-8",
        "headers": {"content-type": f"{media_type}; charset=utf-8"},
    }


def _as_document(value: object) -> dict[str, object]:
    assert isinstance(value, Mapping), "Source.fetch must return a DocumentVersion mapping"
    return {str(key): item for key, item in value.items()}


def _reason(error: _SourceRefusalView) -> str:
    reason: object = error.reason
    if isinstance(reason, Enum):
        reason = reason.value
    assert isinstance(reason, str)
    return reason.casefold().replace("-", "_")


def _fetch_refusal(
    source: _SourcePort,
    request: Mapping[str, object],
    world_clock: Mapping[str, object] | None = None,
) -> _SourceRefusalView:
    with pytest.raises(_source_refusal_type()) as raised:
        source.fetch(request, world_clock if world_clock is not None else _clock())
    return cast(_SourceRefusalView, raised.value)


def _assert_retrieval_metadata(
    document: Mapping[str, object],
    *,
    source: Mapping[str, object],
    adapter_id: str,
    locator: str,
    content: bytes,
    preserver: _Preserver,
) -> None:
    assert document["source_id"] == source["source_id"]
    assert document["byte_size"] == len(content)
    assert document["fetched_at"] == AS_OF
    assert document["recorded_from"] == AS_OF
    assert document["recorded_to"] is None
    retrieval = cast(Mapping[str, object], document["retrieval_context"])
    adapter = cast(Mapping[str, object], source["adapter"])
    assert retrieval == {
        "request_id": retrieval["request_id"],
        "request_digest": retrieval["request_digest"],
        "mode": "replay",
        "world_clock_as_of": AS_OF,
        "locator": locator,
        "adapter_id": adapter_id,
        "adapter_version": adapter["adapter_version"],
        "ingress_port": "Source",
    }
    blob_ref = cast(str, document["blob_ref"])
    assert preserver.blobs[blob_ref] == content
    integrity = cast(Mapping[str, object], document["integrity"])
    assert integrity["verified_content_digest"] == document["content_digest"]
    assert integrity["verified_at"] == AS_OF


def test_public_runtime_factory_exists_without_forbidden_capabilities() -> None:
    """The RED is a missing production behavior, never an import or collection failure."""
    factory = _runtime_factory_or_none()
    assert factory is not None, (
        "BEH-037 requires public create_runtime_source for concrete MIL-1 adapters"
    )
    parameters = set(inspect.signature(factory).parameters)
    assert FORBIDDEN_FACTORY_PARAMETERS.isdisjoint(parameters)

    module = _public_module()
    forbidden_exports = {
        "create_opensanctions_source",
        "OpenSanctionsSource",
        "PrelinkedGraphSource",
        "McpSourceAdapter",
    }
    assert all(not hasattr(module, name) for name in forbidden_exports)


def test_synthetic_adapter_reads_fixture_bytes_deterministically(tmp_path: Path) -> None:
    fixture_root = tmp_path / "fixtures"
    fixture = fixture_root / "m1" / "aurora.txt"
    fixture.parent.mkdir(parents=True)
    content = b"Aurora Holdings S.A. owns Northstar Maritime Ltd.\n"
    fixture.write_bytes(content)
    source_entry = _source_entry("synthetic")
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="synthetic",
        source=source_entry,
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=fixture_root,
    )
    request = {
        "request_id": _request_id("synthetic-aurora"),
        "locator": "synthetic://m1/aurora.txt",
        "fixture_path": "m1/aurora.txt",
        "document_id": str(uuid5(NAMESPACE_URL, "synthetic://m1/aurora")),
        "published_at": "2025-01-15T09:00:00Z",
        "valid_from": "2022-06-01",
        "valid_to": None,
        "media_type": "text/plain",
        "charset": "utf-8",
    }

    first = _as_document(source.fetch(request, _clock(mode="synthetic")))
    second = _as_document(source.fetch(request, _clock(mode="synthetic")))

    assert first == second
    assert first["document_version_id"] == second["document_version_id"]
    assert first["content_digest"] == second["content_digest"]
    assert preserver.blobs[cast(str, first["blob_ref"])] == content
    retrieval = cast(Mapping[str, object], first["retrieval_context"])
    assert retrieval["locator"] == "synthetic://m1/aurora.txt"
    assert retrieval["adapter_id"] == "synthetic"
    assert retrieval["ingress_port"] == "Source"


def test_gleif_constructs_normalized_identity_and_relationship_urls(tmp_path: Path) -> None:
    identity = b'{"data":{"type":"lei-records","id":"5493001KJTIIGC8Y1R12"}}'
    relationship = (
        b'{"data":{"type":"lei-relationships","attributes":{"relationship":'
        b'{"type":"IS_DIRECTLY_CONSOLIDATED_BY"}}}}'
    )
    transport = _RecordingTransport(
        outcomes=[_http_response(identity), _http_response(relationship)]
    )
    source_entry = _source_entry("gleif")
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="gleif",
        source=source_entry,
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
        max_response_bytes=4096,
    )

    identity_document = _as_document(
        source.fetch(
            {
                "request_id": _request_id("gleif-identity"),
                "lei": f"  {GLEIF_LEI.casefold()}  ",
                "resource": "identity",
            },
            _clock(),
        )
    )
    relationship_document = _as_document(
        source.fetch(
            {
                "request_id": _request_id("gleif-direct-parent"),
                "lei": GLEIF_LEI,
                "resource": "direct_parent",
            },
            _clock(),
        )
    )

    identity_url = f"{GLEIF_BASE_URL}/{GLEIF_LEI}"
    relationship_url = f"{GLEIF_BASE_URL}/{GLEIF_LEI}/direct-parent-relationship"
    assert [call.url for call in transport.calls] == [identity_url, relationship_url]
    assert all(call.max_response_bytes == 4096 for call in transport.calls)
    assert all(call.headers.get("Accept") == "application/vnd.api+json" for call in transport.calls)
    assert all("authorization" not in {key.casefold() for key in call.headers} for call in transport.calls)
    assert b"IS_DIRECTLY_CONSOLIDATED_BY" in relationship
    assert b"OWNS" not in relationship
    assert FORBIDDEN_KNOWLEDGE_FIELDS.isdisjoint(identity_document)
    assert FORBIDDEN_KNOWLEDGE_FIELDS.isdisjoint(relationship_document)
    _assert_retrieval_metadata(
        identity_document,
        source=source_entry,
        adapter_id="gleif",
        locator=identity_url,
        content=identity,
        preserver=preserver,
    )
    _assert_retrieval_metadata(
        relationship_document,
        source=source_entry,
        adapter_id="gleif",
        locator=relationship_url,
        content=relationship,
        preserver=preserver,
    )


def test_gleif_missing_parent_is_retained_data_not_an_ownership_or_ending_fact(
    tmp_path: Path,
) -> None:
    missing_relationship = (
        b'{"data":null,"meta":{"relationship":{"type":'
        b'"IS_DIRECTLY_CONSOLIDATED_BY","exception":"NATURAL_PERSONS"}}}'
    )
    transport = _RecordingTransport(outcomes=[_http_response(missing_relationship)])
    source_entry = _source_entry("gleif")
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="gleif",
        source=source_entry,
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
    )

    document = _as_document(
        source.fetch(
            {
                "request_id": _request_id("gleif-missing-direct-parent"),
                "lei": GLEIF_LEI,
                "resource": "direct_parent",
            },
            _clock(),
        )
    )

    locator = f"{GLEIF_BASE_URL}/{GLEIF_LEI}/direct-parent-relationship"
    _assert_retrieval_metadata(
        document,
        source=source_entry,
        adapter_id="gleif",
        locator=locator,
        content=missing_relationship,
        preserver=preserver,
    )
    assert FORBIDDEN_KNOWLEDGE_FIELDS.isdisjoint(document)
    assert document["valid_to"] is None
    assert preserver.blobs[cast(str, document["blob_ref"])] == missing_relationship


def test_approved_web_fetch_is_allowlisted_bounded_and_credential_free(tmp_path: Path) -> None:
    content = b"<html><body>Public company record</body></html>"
    transport = _RecordingTransport(
        outcomes=[_http_response(content, media_type="text/html")]
    )
    source_entry = _source_entry("web-fetch")
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="web-fetch",
        source=source_entry,
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
        approved_web_origins=("https://approved.example",),
        max_response_bytes=64,
    )
    locator = "https://approved.example/public/company.html?lang=en"
    document = _as_document(
        source.fetch(
            {"request_id": _request_id("approved-web"), "locator": locator},
            _clock(),
        )
    )

    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call.url == locator
    assert call.max_response_bytes == 64
    assert "nodetrust" in call.headers.get("User-Agent", "").casefold()
    assert {key.casefold() for key in call.headers}.isdisjoint(
        {"authorization", "cookie", "proxy-authorization"}
    )
    _assert_retrieval_metadata(
        document,
        source=source_entry,
        adapter_id="web-fetch",
        locator=locator,
        content=content,
        preserver=preserver,
    )


def test_web_fetch_refuses_nonapproved_origin_before_transport(tmp_path: Path) -> None:
    transport = _RecordingTransport(outcomes=[])
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="web-fetch",
        source=_source_entry("web-fetch"),
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
        approved_web_origins=("https://approved.example",),
        max_response_bytes=64,
    )

    refusal = _fetch_refusal(
        source,
        {
            "request_id": _request_id("disallowed-web"),
            "locator": "https://unapproved.example/company",
        },
    )

    assert any(token in _reason(refusal) for token in ("allow", "source", "ineligible"))
    assert not transport.calls
    assert not preserver.blobs


def test_web_fetch_refuses_response_over_configured_bound(tmp_path: Path) -> None:
    transport = _RecordingTransport(outcomes=[_http_response(b"x" * 33)])
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="web-fetch",
        source=_source_entry("web-fetch"),
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
        approved_web_origins=("https://approved.example",),
        max_response_bytes=32,
    )

    refusal = _fetch_refusal(
        source,
        {
            "request_id": _request_id("oversized-web"),
            "locator": "https://approved.example/company",
        },
    )

    assert _reason(refusal) == "response_too_large"
    assert "32" in refusal.detail
    assert not preserver.blobs


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    (
        ("identifier", None),
        ("terms_url", ""),
        ("redistribution", None),
        ("retention", "request_lifetime"),
    ),
)
def test_licence_metadata_is_required_before_transport(
    tmp_path: Path,
    field_name: str,
    invalid_value: object,
) -> None:
    source_entry = _source_entry("gleif")
    legal = cast(dict[str, object], source_entry["legal"])
    licence = cast(dict[str, object], legal["licence"])
    licence[field_name] = invalid_value
    transport = _RecordingTransport(outcomes=[_http_response(b"should not be fetched")])
    source = _runtime_factory()(
        adapter_id="gleif",
        source=source_entry,
        preserve=_Preserver(),
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
    )

    refusal = _fetch_refusal(
        source,
        {
            "request_id": _request_id(f"licence-{field_name}"),
            "lei": GLEIF_LEI,
            "resource": "identity",
        },
    )

    assert any(token in _reason(refusal) for token in ("licence", "license", "retention"))
    assert not transport.calls


@pytest.mark.parametrize(
    ("mode", "published_at", "expected_reason"),
    (
        ("replay", "2026-09-09T00:00:00Z", "published_after_as_of"),
        ("replay", None, "undated_replay"),
    ),
)
def test_http_adapters_refuse_future_and_undated_replay_material(
    tmp_path: Path,
    mode: str,
    published_at: str | None,
    expected_reason: str,
) -> None:
    transport = _RecordingTransport(
        outcomes=[_http_response(b'{"data":{}}', published_at=published_at)]
    )
    preserver = _Preserver()
    source = _runtime_factory()(
        adapter_id="gleif",
        source=_source_entry("gleif"),
        preserve=preserver,
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
    )

    refusal = _fetch_refusal(
        source,
        {
            "request_id": _request_id(f"clock-{expected_reason}"),
            "lei": GLEIF_LEI,
            "resource": "identity",
        },
        _clock(mode=mode),
    )

    assert _reason(refusal) == expected_reason
    assert len(transport.calls) == 1
    assert not preserver.blobs


@pytest.mark.parametrize(
    "outcome",
    (
        TimeoutError("timed out while connecting to the public endpoint"),
        _http_response(b"service unavailable", status_code=503),
    ),
)
def test_transport_failures_become_actionable_typed_refusals(
    tmp_path: Path,
    outcome: Mapping[str, object] | BaseException,
) -> None:
    transport = _RecordingTransport(outcomes=[outcome])
    source = _runtime_factory()(
        adapter_id="gleif",
        source=_source_entry("gleif"),
        preserve=_Preserver(),
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
        http_transport=transport,
    )

    refusal = _fetch_refusal(
        source,
        {
            "request_id": _request_id("transport-failure"),
            "lei": GLEIF_LEI,
            "resource": "identity",
        },
    )

    assert _reason(refusal) == "transport_failure"
    assert GLEIF_LEI in refusal.detail
    assert any(token in refusal.detail.casefold() for token in ("503", "timeout", "timed out"))


def test_forbidden_aggregator_and_mcp_paths_are_unrepresentable(tmp_path: Path) -> None:
    factory = _runtime_factory()
    parameters = set(inspect.signature(factory).parameters)
    assert FORBIDDEN_FACTORY_PARAMETERS.isdisjoint(parameters)

    for adapter_id in FORBIDDEN_RUNTIME_ADAPTERS:
        with pytest.raises(ValueError, match="unsupported"):
            factory(
                adapter_id=adapter_id,
                source=_source_entry("gleif"),
                preserve=_Preserver(),
                acquire_rate_limit=lambda _source_id: True,
                fixture_root=tmp_path,
                http_transport=_RecordingTransport(outcomes=[]),
            )


def test_runtime_source_objects_hold_no_database_handle(tmp_path: Path) -> None:
    source = _runtime_factory()(
        adapter_id="synthetic",
        source=_source_entry("synthetic"),
        preserve=_Preserver(),
        acquire_rate_limit=lambda _source_id: True,
        fixture_root=tmp_path,
    )

    assert all(not hasattr(source, name) for name in FORBIDDEN_FACTORY_PARAMETERS)
