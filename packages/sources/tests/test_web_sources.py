from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from nodetrust_contracts import DocumentVersion
from nodetrust_sources import WebSources, validate_public_url
from nodetrust_sources.registry import GLEIF_SOURCE


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/private",
        "http://[::1]/private",
        "https://localhost/",
        "https://metadata.google.internal/",
        "https://opensanctions.org/",
        "https://company-lens.example/",
        "https://pre-linked-sanctions-graph.example/",
        "https://user:password@example.com/",
        "file:///etc/passwd",
    ],
)
def test_private_and_reference_sources_are_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        validate_public_url(url)


def test_web_retention_keeps_unknown_time_and_complete_signed_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "nodetrust_sources.web.validate_public_url", lambda url: ("api.gleif.org", "1.1.1.1", 443)
    )

    def retrieve(url: str, **kwargs: Any) -> tuple[bytes, str]:
        if url.endswith("/robots.txt"):
            return b"User-agent: *\nAllow: /", "text/plain"
        return b'{"name":"Example"}', "application/vnd.api+json"

    monkeypatch.setattr("nodetrust_sources.web.public_get", retrieve)
    source = deepcopy(GLEIF_SOURCE)
    source["adapter"]["adapter_id"] = "web-fetch"
    source["legal"]["robots"]["state"] = "respected"
    source["legal"]["robots"]["user_agent"] = "NodeTrust"
    adapter = WebSources(blob_root=tmp_path, registry={"api.gleif.org": source})
    result: Any = adapter.fetch(
        {"url": "https://api.gleif.org/record"}, {"mode": "live", "as_of": "2026-09-19T12:00:00Z"}
    )
    document = DocumentVersion.model_validate(result["document"])
    assert document.published_at is None
    assert document.published_at_unknown_reason
    assert document.blob_ref.startswith("blob:sha256:")
    assert result["raw_text"] == '{"name":"Example"}'


def test_unregistered_public_web_is_preview_only_and_not_ingestion_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nodetrust_sources.web import SourceFetchError

    monkeypatch.setattr(
        "nodetrust_sources.web.validate_public_url",
        lambda url: ("official.example", "1.1.1.1", 443),
    )
    monkeypatch.setattr(
        "nodetrust_sources.web.public_get",
        lambda url: (b"User-agent: *\nAllow: /", "text/plain")
        if url.endswith("robots.txt")
        else (b"<main><h1>Jane</h1><p>President and CFO</p></main>", "text/html"),
    )
    source = WebSources(blob_root=tmp_path, registry={})
    clock = {"mode": "live", "as_of": "2026-09-19T12:00:00Z"}
    with pytest.raises(SourceFetchError, match="approved source policy"):
        source.fetch({"url": "https://official.example/leadership"}, clock)
    result: Any = source.fetch(
        {"url": "https://official.example/leadership", "purpose": "preview"}, clock
    )
    assert result["preview_only"] and result["source"] is None
    assert "Jane\nPresident and CFO" in result["text"]
    assert result["document"]["content_digest"].startswith("sha256:")
    assert result["document"]["published_at"] is None


def test_preview_still_obeys_robots_and_replay_time_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nodetrust_sources.port import SourceRefusal
    from nodetrust_sources.web import SourceFetchError

    monkeypatch.setattr(
        "nodetrust_sources.web.validate_public_url",
        lambda url: ("official.example", "1.1.1.1", 443),
    )
    monkeypatch.setattr(
        "nodetrust_sources.web.public_get",
        lambda url: (b"User-agent: *\nDisallow: /", "text/plain"),
    )
    source = WebSources(blob_root=tmp_path, registry={})
    request = {"url": "https://official.example/leadership", "purpose": "preview"}
    with pytest.raises(SourceFetchError, match="robots"):
        source.fetch(request, {"mode": "live", "as_of": "2026-09-19T12:00:00Z"})
    monkeypatch.setattr(
        "nodetrust_sources.web.public_get", lambda url: (b"User-agent: *\nAllow: /", "text/plain")
    )
    with pytest.raises(SourceRefusal, match="undated publication"):
        source.fetch(request, {"mode": "replay", "as_of": "2026-09-19T12:00:00Z"})
