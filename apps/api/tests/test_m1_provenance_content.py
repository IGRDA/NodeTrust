"""BEH-020 retained-evidence content boundary acceptance tests.

The HTTP service may reveal retained bytes only after traversing the exact accepted
fact-version citation chain.  Filesystem containment and verified reads belong behind
the injected narrow reader; this transport never receives a path or a preservation
capability.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
from typing import Any, Protocol, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st

api_main = importlib.import_module("nodetrust_api.main")
runtime = importlib.import_module("nodetrust_api.runtime")

FACT_ID = uuid5(NAMESPACE_URL, "T343 accepted fact")
OTHER_FACT_ID = uuid5(NAMESPACE_URL, "T343 unrelated fact")
EVIDENCE_ID = uuid5(NAMESPACE_URL, "T343 selected evidence")
OTHER_EVIDENCE_ID = uuid5(NAMESPACE_URL, "T343 unrelated evidence")
DOCUMENT_VERSION_ID = uuid5(NAMESPACE_URL, "T343 selected document version")
OTHER_DOCUMENT_VERSION_ID = uuid5(NAMESPACE_URL, "T343 unrelated document version")
SOURCE_ID = uuid5(NAMESPACE_URL, "T343 approved source")
OTHER_SOURCE_ID = uuid5(NAMESPACE_URL, "T358 unrelated approved source")
RUN_ID = uuid5(NAMESPACE_URL, "T343 completed run")
DECISION_ID = uuid5(NAMESPACE_URL, "T343 acceptance decision")
CLAIM_ID = uuid5(NAMESPACE_URL, "T343 accepted claim")
ASSERTION_ID = uuid5(NAMESPACE_URL, "T343 rendered assertion")
VERSION_NO = 7

RETAINED_BYTES = "Evidence: Aurora owns Northstar.\n".encode()
CONTENT_HEX = sha256(RETAINED_BYTES).hexdigest()
CONTENT_DIGEST = f"sha256:{CONTENT_HEX}"
BLOB_REF = f"blob:{CONTENT_DIGEST}"
OTHER_BYTES = b"unrelated retained document"
OTHER_CONTENT_HEX = sha256(OTHER_BYTES).hexdigest()
OTHER_BLOB_REF = f"blob:sha256:{OTHER_CONTENT_HEX}"
HTML_BYTES = b"<!doctype html><script>top.location='https://attacker.invalid'</script>"
HTML_CONTENT_DIGEST = f"sha256:{sha256(HTML_BYTES).hexdigest()}"
HTML_BLOB_REF = f"blob:{HTML_CONTENT_DIGEST}"
CONTENT_PATH = f"/facts/{FACT_ID}/versions/{VERSION_NO}/evidence/{EVIDENCE_ID}/content"
ROUTE_TEMPLATE = "/facts/{fact_id}/versions/{version_no}/evidence/{evidence_id}/content"
_STRICT_BLOB_REF = re.compile(r"blob:sha256:[0-9a-f]{64}\Z")
_DEFAULT_CONTENT = object()
# Exact active-content policy: opaque sandbox origin plus no fetch, base, or form target.
_ACTIVE_CONTENT_CSP = "sandbox; default-src 'none'; base-uri 'none'; form-action 'none'"


@dataclass(frozen=True, slots=True)
class _Assertion:
    assertion_id: UUID
    fact_id: UUID
    fact_version_no: int


@dataclass(frozen=True, slots=True)
class _Fact:
    fact_id: UUID
    version_no: int
    decision_id: UUID
    run_id: UUID
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class _Decision:
    decision_id: UUID
    fact_id: UUID
    fact_version_no: int
    claim_id: UUID
    run_id: UUID
    disposition: str


@dataclass(frozen=True, slots=True)
class _Claim:
    claim_id: UUID
    run_id: UUID
    evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class _EvidenceSpan:
    evidence_id: UUID
    document_version_id: UUID
    verdict: str


@dataclass(frozen=True, slots=True)
class _DocumentVersion:
    document_version_id: UUID
    source_id: UUID
    content_digest: str
    blob_ref: str
    published_at: datetime | None
    published_at_unknown_reason: str | None
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class _CitationContent:
    evidence_id: UUID
    document_version_id: UUID
    blob_ref: str
    content_digest: str
    media_type: str
    charset: str | None


@dataclass(frozen=True, slots=True)
class _Source:
    source_id: UUID
    producer_use: str


@dataclass(frozen=True, slots=True)
class _Run:
    run_id: UUID
    state: str


@dataclass(frozen=True, slots=True)
class _CitationChain:
    assertion: _Assertion
    fact: _Fact
    decision: _Decision
    claim: _Claim
    evidence_spans: tuple[_EvidenceSpan, ...]
    document_versions: tuple[_DocumentVersion, ...]
    sources: tuple[_Source, ...]
    run: _Run


def _completed_chain() -> _CitationChain:
    return _CitationChain(
        assertion=_Assertion(ASSERTION_ID, FACT_ID, VERSION_NO),
        fact=_Fact(FACT_ID, VERSION_NO, DECISION_ID, RUN_ID, (EVIDENCE_ID,)),
        decision=_Decision(
            DECISION_ID,
            FACT_ID,
            VERSION_NO,
            CLAIM_ID,
            RUN_ID,
            "accept",
        ),
        claim=_Claim(CLAIM_ID, RUN_ID, (EVIDENCE_ID,)),
        evidence_spans=(_EvidenceSpan(EVIDENCE_ID, DOCUMENT_VERSION_ID, "entailed"),),
        document_versions=(
            _DocumentVersion(
                DOCUMENT_VERSION_ID,
                SOURCE_ID,
                CONTENT_DIGEST,
                BLOB_REF,
                datetime.fromisoformat("2026-07-01T09:00:00+00:00"),
                None,
                datetime.fromisoformat("2026-07-02T10:00:00+00:00"),
            ),
        ),
        sources=(_Source(SOURCE_ID, "evidence"),),
        run=_Run(RUN_ID, "completed"),
    )


def _citation_content() -> _CitationContent:
    return _CitationContent(
        evidence_id=EVIDENCE_ID,
        document_version_id=DOCUMENT_VERSION_ID,
        blob_ref=BLOB_REF,
        content_digest=CONTENT_DIGEST,
        media_type="text/plain",
        charset="utf-8",
    )


class _StorageReads:
    def __init__(
        self,
        chain: _CitationChain | None,
        content: _CitationContent | None,
    ) -> None:
        self.chain = chain
        self.content = content
        self.calls: list[tuple[object, ...]] = []

    def get_citation_chain(
        self,
        fact_id: UUID,
        *,
        version_no: int,
    ) -> _CitationChain | None:
        self.calls.append(("get_citation_chain", fact_id, version_no))
        return self.chain

    def get_citation_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> _CitationContent | None:
        self.calls.append(("get_citation_content", fact_id, version_no, evidence_id))
        return self.content

    def verify_ready(self) -> None:
        raise AssertionError("content reads do not perform an unrelated readiness probe")

    def get_latest_fact_version(self, fact_id: UUID) -> int | None:
        raise AssertionError(
            f"content route must use its explicit version, not latest for {fact_id}"
        )

    def get_fact_run_status(self, fact_id: UUID, *, version_no: int) -> object | None:
        raise AssertionError(
            f"a loaded citation chain supplies its own run state: {fact_id}/{version_no}"
        )

    def get_completed_run_envelope(self, run_id: UUID) -> object | None:
        raise AssertionError(f"content route must not perform a second run lookup: {run_id}")


class _RunSubmissions:
    def start_run(self, request: object) -> object:
        raise AssertionError("retained-content reads cannot submit research")

    def get_run(self, run_id: UUID) -> object | None:
        raise AssertionError(f"retained-content reads cannot inspect the mailbox: {run_id}")


class _VerifiedReader:
    """Test double with the complete capability expected by the API boundary."""

    def __init__(self, outcome: bytes | Exception) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, str]] = []

    def read_verified(self, blob_ref: str, expected_content_digest: str) -> bytes:
        self.calls.append((blob_ref, expected_content_digest))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _ContentAdapter(Protocol):
    def evidence_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> object: ...


class _RouteSurfacePorts:
    """A route-registration double; none of its operations should be called."""

    def profile(self, request: object) -> object:
        raise AssertionError("not called")

    def start_run(self, request: object) -> object:
        raise AssertionError("not called")

    def get_run(self, run_id: UUID) -> object:
        raise AssertionError(f"not called: {run_id}")

    def explain_fact(self, fact_id: UUID, version: int | None) -> object:
        raise AssertionError(f"not called: {fact_id}/{version}")

    def delta(self, request: object) -> object:
        raise AssertionError("not called")

    def evidence_content(
        self,
        fact_id: UUID,
        *,
        version_no: int,
        evidence_id: UUID,
    ) -> object:
        raise AssertionError(f"not called: {fact_id}/{version_no}/{evidence_id}")


def _adapter(
    reads: _StorageReads,
    reader: _VerifiedReader,
) -> _ContentAdapter:
    adapter_type = getattr(runtime, "PostgresAcceptedKnowledgePorts", None)
    assert isinstance(adapter_type, type)
    try:
        adapter = adapter_type(
            storage_read_port=reads,
            run_submission_port=_RunSubmissions(),
            verified_blob_reader=reader,
        )
    except TypeError as error:
        pytest.fail(
            "BEH-020 requires the API adapter to accept only a narrow verified_blob_reader "
            f"alongside its accepted-knowledge port: {error}",
            pytrace=False,
        )
    return cast(_ContentAdapter, adapter)


def _app(ports: object) -> FastAPI:
    factory = cast(Callable[[Any], FastAPI], getattr(api_main, "create_app"))
    return factory(ports)


def _client(reads: _StorageReads, reader: _VerifiedReader) -> TestClient:
    return TestClient(_app(_adapter(reads, reader)), raise_server_exceptions=False)


def _content_response(
    chain: _CitationChain | None,
    reader: _VerifiedReader,
    *,
    content: _CitationContent | None | object = _DEFAULT_CONTENT,
    path: str = CONTENT_PATH,
) -> tuple[object, _StorageReads]:
    resolved_content = (
        _citation_content()
        if content is _DEFAULT_CONTENT
        else cast(_CitationContent | None, content)
    )
    reads = _StorageReads(chain, resolved_content)
    with _client(reads, reader) as client:
        response = client.get(path)
    return response, reads


def _with_assertion_fact_mismatch(chain: _CitationChain) -> _CitationChain:
    return replace(chain, assertion=replace(chain.assertion, fact_id=OTHER_FACT_ID))


def _with_fact_id_mismatch(chain: _CitationChain) -> _CitationChain:
    return replace(chain, fact=replace(chain.fact, fact_id=OTHER_FACT_ID))


def _with_fact_version_mismatch(chain: _CitationChain) -> _CitationChain:
    return replace(chain, fact=replace(chain.fact, version_no=VERSION_NO + 1))


def _with_decision_mismatch(chain: _CitationChain) -> _CitationChain:
    return replace(chain, decision=replace(chain.decision, fact_id=OTHER_FACT_ID))


def _with_claim_mismatch(chain: _CitationChain) -> _CitationChain:
    return replace(chain, claim=replace(chain.claim, claim_id=uuid5(NAMESPACE_URL, "other claim")))


def _without_fact_evidence(chain: _CitationChain) -> _CitationChain:
    return replace(chain, fact=replace(chain.fact, evidence_ids=(OTHER_EVIDENCE_ID,)))


def _without_claim_evidence(chain: _CitationChain) -> _CitationChain:
    return replace(chain, claim=replace(chain.claim, evidence_ids=(OTHER_EVIDENCE_ID,)))


def _with_unentailed_evidence(chain: _CitationChain) -> _CitationChain:
    span = replace(chain.evidence_spans[0], verdict="contradicted")
    return replace(chain, evidence_spans=(span,))


def _without_referenced_document(chain: _CitationChain) -> _CitationChain:
    return replace(chain, document_versions=())


def _with_ambiguous_evidence_span(chain: _CitationChain) -> _CitationChain:
    second_span = replace(
        chain.evidence_spans[0],
        document_version_id=OTHER_DOCUMENT_VERSION_ID,
    )
    second_document = replace(
        chain.document_versions[0],
        document_version_id=OTHER_DOCUMENT_VERSION_ID,
        content_digest=f"sha256:{OTHER_CONTENT_HEX}",
        blob_ref=OTHER_BLOB_REF,
    )
    return replace(
        chain,
        evidence_spans=(*chain.evidence_spans, second_span),
        document_versions=(*chain.document_versions, second_document),
    )


def _with_duplicate_document_identity(chain: _CitationChain) -> _CitationChain:
    duplicate = replace(
        chain.document_versions[0],
        content_digest=f"sha256:{OTHER_CONTENT_HEX}",
        blob_ref=OTHER_BLOB_REF,
    )
    return replace(chain, document_versions=(*chain.document_versions, duplicate))


def _with_orphan_document(chain: _CitationChain) -> _CitationChain:
    orphan = replace(
        chain.document_versions[0],
        document_version_id=OTHER_DOCUMENT_VERSION_ID,
        content_digest=f"sha256:{OTHER_CONTENT_HEX}",
        blob_ref=OTHER_BLOB_REF,
    )
    return replace(chain, document_versions=(*chain.document_versions, orphan))


def _with_orphan_evidence_closure(chain: _CitationChain) -> _CitationChain:
    orphan_span = _EvidenceSpan(
        OTHER_EVIDENCE_ID,
        OTHER_DOCUMENT_VERSION_ID,
        "entailed",
    )
    orphan_document = replace(
        chain.document_versions[0],
        document_version_id=OTHER_DOCUMENT_VERSION_ID,
        source_id=OTHER_SOURCE_ID,
        content_digest=f"sha256:{OTHER_CONTENT_HEX}",
        blob_ref=OTHER_BLOB_REF,
    )
    orphan_source = _Source(OTHER_SOURCE_ID, "evidence")
    return replace(
        chain,
        evidence_spans=(*chain.evidence_spans, orphan_span),
        document_versions=(*chain.document_versions, orphan_document),
        sources=(*chain.sources, orphan_source),
    )


def _without_referenced_source(chain: _CitationChain) -> _CitationChain:
    return replace(chain, sources=())


def _with_cross_run_reference(chain: _CitationChain) -> _CitationChain:
    return replace(
        chain,
        claim=replace(chain.claim, run_id=uuid5(NAMESPACE_URL, "unrelated run")),
    )


_INVALID_CHAIN_CASES: tuple[tuple[str, Callable[[_CitationChain], _CitationChain]], ...] = (
    ("assertion_fact_mismatch", _with_assertion_fact_mismatch),
    ("fact_id_mismatch", _with_fact_id_mismatch),
    ("fact_version_mismatch", _with_fact_version_mismatch),
    ("decision_mismatch", _with_decision_mismatch),
    ("claim_mismatch", _with_claim_mismatch),
    ("fact_evidence_mismatch", _without_fact_evidence),
    ("claim_evidence_mismatch", _without_claim_evidence),
    ("unentailed_evidence", _with_unentailed_evidence),
    ("missing_document", _without_referenced_document),
    ("ambiguous_evidence", _with_ambiguous_evidence_span),
    ("duplicate_document", _with_duplicate_document_identity),
    ("orphan_document", _with_orphan_document),
    ("missing_source", _without_referenced_source),
    ("cross_run_reference", _with_cross_run_reference),
)


def test_beh_020_exposes_only_the_fact_version_evidence_content_route() -> None:
    app = _app(_RouteSurfacePorts())
    content_routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == ROUTE_TEMPLATE
        and "GET" in (route.methods or set())
    ]

    assert len(content_routes) == 1, (
        "BEH-020 requires one unversioned, fact/version/evidence-scoped content operation; "
        "the deployment gateway owns /api/v1"
    )
    generic_content_routes = [
        route.path
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path != ROUTE_TEMPLATE
        and any(
            marker in route.path.casefold()
            for marker in (
                "/documents/",
                "{document_id}",
                "{document_version_id}",
                "{blob_ref}",
                "{path",
            )
        )
    ]
    assert generic_content_routes == []


@pytest.mark.parametrize(
    ("media_type", "charset", "expected_content_type"),
    (
        ("text/plain", "utf-8", "text/plain; charset=utf-8"),
        ("application/pdf", None, "application/pdf"),
    ),
)
def test_beh_020_returns_only_the_selected_verified_document_bytes_with_authoritative_media_type(
    media_type: str,
    charset: str | None,
    expected_content_type: str,
) -> None:
    chain = _completed_chain()
    content = replace(_citation_content(), media_type=media_type, charset=charset)
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(chain, reader, content=content)

    assert getattr(response, "status_code") == 200, getattr(response, "text")
    assert getattr(response, "content") == RETAINED_BYTES
    assert getattr(response, "headers")["content-type"] == expected_content_type
    assert reads.calls == [
        ("get_citation_chain", FACT_ID, VERSION_NO),
        ("get_citation_content", FACT_ID, VERSION_NO, EVIDENCE_ID),
    ]
    assert reader.calls == [(BLOB_REF, CONTENT_DIGEST)]


def test_t358_beh_020_active_html_is_downloaded_with_exact_bytes_and_a_closed_sandbox() -> None:
    chain = _completed_chain()
    chain = replace(
        chain,
        document_versions=(
            replace(
                chain.document_versions[0],
                content_digest=HTML_CONTENT_DIGEST,
                blob_ref=HTML_BLOB_REF,
            ),
        ),
    )
    content = replace(
        _citation_content(),
        content_digest=HTML_CONTENT_DIGEST,
        blob_ref=HTML_BLOB_REF,
        media_type="text/html",
        charset="utf-8",
    )
    reader = _VerifiedReader(HTML_BYTES)

    response, reads = _content_response(chain, reader, content=content)

    assert getattr(response, "status_code") == 200, getattr(response, "text")
    assert getattr(response, "content") == HTML_BYTES
    headers = getattr(response, "headers")
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert headers.get("content-disposition") == "attachment"
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("content-security-policy") == _ACTIVE_CONTENT_CSP
    assert reads.calls == [
        ("get_citation_chain", FACT_ID, VERSION_NO),
        ("get_citation_content", FACT_ID, VERSION_NO, EVIDENCE_ID),
    ]
    assert reader.calls == [(HTML_BLOB_REF, HTML_CONTENT_DIGEST)]


def test_beh_020_requires_an_explicit_positive_fact_version_before_any_read() -> None:
    chain = _completed_chain()
    reader = _VerifiedReader(RETAINED_BYTES)
    invalid_path = f"/facts/{FACT_ID}/versions/0/evidence/{EVIDENCE_ID}/content"

    response, reads = _content_response(chain, reader, path=invalid_path)

    assert getattr(response, "status_code") == 422, getattr(response, "text")
    assert reads.calls == []
    assert reader.calls == []


def test_beh_020_absent_fact_version_or_evidence_is_value_safe_and_never_reads_a_blob() -> None:
    missing_reader = _VerifiedReader(RETAINED_BYTES)
    missing_response, missing_reads = _content_response(None, missing_reader)
    unrelated_reader = _VerifiedReader(RETAINED_BYTES)
    unrelated_path = f"/facts/{FACT_ID}/versions/{VERSION_NO}/evidence/{OTHER_EVIDENCE_ID}/content"
    unrelated_response, unrelated_reads = _content_response(
        _completed_chain(),
        unrelated_reader,
        path=unrelated_path,
    )

    for response in (missing_response, unrelated_response):
        assert getattr(response, "status_code") == 404, getattr(response, "text")
        assert getattr(response, "json")() == {"detail": {"code": "EVIDENCE_CONTENT_NOT_FOUND"}}
    assert missing_reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert unrelated_reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert missing_reader.calls == []
    assert unrelated_reader.calls == []


@pytest.mark.parametrize(
    ("case_name", "mutate"),
    _INVALID_CHAIN_CASES,
    ids=[case[0] for case in _INVALID_CHAIN_CASES],
)
def test_beh_020_malformed_or_ambiguous_citation_closure_fails_before_blob_access(
    case_name: str,
    mutate: Callable[[_CitationChain], _CitationChain],
) -> None:
    del case_name
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(mutate(_completed_chain()), reader)

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {"detail": {"code": "CITATION_CHAIN_INVALID"}}
    assert reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert reader.calls == []


def test_t358_beh_020_orphan_evidence_with_complete_document_chain_fails_before_blob_access(
) -> None:
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(
        _with_orphan_evidence_closure(_completed_chain()),
        reader,
    )

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {"detail": {"code": "CITATION_CHAIN_INVALID"}}
    assert reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert reader.calls == []


def test_t358_beh_020_empty_citation_closure_fails_before_blob_access() -> None:
    chain = _completed_chain()
    empty_chain = replace(
        chain,
        fact=replace(chain.fact, evidence_ids=()),
        claim=replace(chain.claim, evidence_ids=()),
        evidence_spans=(),
        document_versions=(),
        sources=(),
    )
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(empty_chain, reader)

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {"detail": {"code": "CITATION_CHAIN_INVALID"}}
    assert reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert reader.calls == []


def test_beh_020_noncompleted_citation_run_is_not_presented_as_retained_evidence() -> None:
    chain = _completed_chain()
    chain = replace(chain, run=replace(chain.run, state="partial"))
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(chain, reader)

    assert getattr(response, "status_code") == 409, getattr(response, "text")
    assert getattr(response, "json")() == {
        "detail": {
            "code": "EVIDENCE_CONTENT_NOT_READY",
            "run_id": str(RUN_ID),
            "run_state": "partial",
            "next_option": "Retry after checkpoint verification completes.",
        }
    }
    assert reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert reader.calls == []


@pytest.mark.parametrize(
    "blob_ref",
    (
        "../../etc/passwd",
        "blob:sha256:../../etc/passwd",
        f"blob:sha256:{'A' * 64}",
        f"blob:sha256:{'0' * 63}",
        f"blob:sha256:{'0' * 64}/child",
        f"blob:sha256:{'0' * 64}?path=/etc/passwd",
    ),
)
def test_beh_020_traversal_shaped_or_noncanonical_blob_refs_never_reach_the_reader(
    blob_ref: str,
) -> None:
    chain = _completed_chain()
    chain = replace(
        chain,
        document_versions=(replace(chain.document_versions[0], blob_ref=blob_ref),),
    )
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(chain, reader)

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {
        "detail": {"code": "RETAINED_EVIDENCE_INTEGRITY_FAILURE"}
    }
    assert reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert reader.calls == []


@hypothesis_settings(max_examples=32, deadline=None)
@given(
    blob_ref=st.text(max_size=100).filter(lambda value: _STRICT_BLOB_REF.fullmatch(value) is None)
)
def test_beh_020_only_strict_content_addresses_can_cross_the_verified_reader_port(
    blob_ref: str,
) -> None:
    chain = _completed_chain()
    chain = replace(
        chain,
        document_versions=(replace(chain.document_versions[0], blob_ref=blob_ref),),
    )
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(chain, reader)

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert reads.calls == [("get_citation_chain", FACT_ID, VERSION_NO)]
    assert reader.calls == []


def test_beh_020_missing_provenance_scoped_content_descriptor_fails_closed() -> None:
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(
        _completed_chain(),
        reader,
        content=None,
    )

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {
        "detail": {"code": "CITATION_CONTENT_READ_MODEL_INCOMPLETE"}
    }
    assert reads.calls == [
        ("get_citation_chain", FACT_ID, VERSION_NO),
        ("get_citation_content", FACT_ID, VERSION_NO, EVIDENCE_ID),
    ]
    assert reader.calls == []


@pytest.mark.parametrize(
    ("field_name", "content"),
    (
        ("evidence_id", replace(_citation_content(), evidence_id=OTHER_EVIDENCE_ID)),
        (
            "document_version_id",
            replace(
                _citation_content(),
                document_version_id=OTHER_DOCUMENT_VERSION_ID,
            ),
        ),
        ("blob_ref", replace(_citation_content(), blob_ref=OTHER_BLOB_REF)),
        (
            "content_digest",
            replace(
                _citation_content(),
                content_digest=f"sha256:{OTHER_CONTENT_HEX}",
            ),
        ),
    ),
)
def test_beh_020_content_descriptor_must_match_the_selected_chain_member_before_blob_access(
    field_name: str,
    content: _CitationContent,
) -> None:
    del field_name
    reader = _VerifiedReader(RETAINED_BYTES)

    response, reads = _content_response(
        _completed_chain(),
        reader,
        content=content,
    )

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {"detail": {"code": "CITATION_CONTENT_INVALID"}}
    assert reads.calls == [
        ("get_citation_chain", FACT_ID, VERSION_NO),
        ("get_citation_content", FACT_ID, VERSION_NO, EVIDENCE_ID),
    ]
    assert reader.calls == []


@pytest.mark.parametrize(
    "failure",
    (
        FileNotFoundError("missing retained blob at /private/evidence/secret"),
        ValueError("tampered bytes contained PRIVATE SOURCE CONTENT"),
        OSError("refused symlink to /private/operator-key"),
    ),
    ids=("missing", "tampered", "symlink"),
)
def test_beh_020_reader_failures_are_closed_and_never_leak_paths_or_source_content(
    failure: Exception,
) -> None:
    reader = _VerifiedReader(failure)

    response, reads = _content_response(_completed_chain(), reader)

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {"detail": {"code": "RETAINED_EVIDENCE_UNAVAILABLE"}}
    serialized = getattr(response, "text").casefold()
    assert "/private" not in serialized
    assert "source content" not in serialized
    assert "operator-key" not in serialized
    assert reads.calls == [
        ("get_citation_chain", FACT_ID, VERSION_NO),
        ("get_citation_content", FACT_ID, VERSION_NO, EVIDENCE_ID),
    ]
    assert reader.calls == [(BLOB_REF, CONTENT_DIGEST)]


def test_beh_020_api_independently_rejects_bytes_that_do_not_match_the_chain_digest() -> None:
    reader = _VerifiedReader(b"different bytes despite a successful reader return")

    response, reads = _content_response(_completed_chain(), reader)

    assert getattr(response, "status_code") == 503, getattr(response, "text")
    assert getattr(response, "json")() == {
        "detail": {"code": "RETAINED_EVIDENCE_INTEGRITY_FAILURE"}
    }
    assert reads.calls == [
        ("get_citation_chain", FACT_ID, VERSION_NO),
        ("get_citation_content", FACT_ID, VERSION_NO, EVIDENCE_ID),
    ]
    assert reader.calls == [(BLOB_REF, CONTENT_DIGEST)]


def test_beh_020_public_api_port_exposes_no_generic_content_or_source_capability() -> None:
    accepted_ports = getattr(api_main, "AcceptedKnowledgePorts")
    public_operations = {
        name
        for name, value in vars(accepted_ports).items()
        if not name.startswith("_") and callable(value)
    }
    forbidden = {
        "fetch",
        "open",
        "preserve",
        "read",
        "read_blob",
        "read_document",
        "read_path",
        "source",
    }

    assert public_operations.isdisjoint(forbidden), (
        "the HTTP boundary may expose only a fact/version/evidence-scoped operation, never a "
        f"generic retained-document or Source capability: {public_operations & forbidden}"
    )
