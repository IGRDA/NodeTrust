"""Discovery search: Brave when configured, SearXNG as backup, and outages that say so."""

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from nodetrust_sources.web import SourceFetchError, WebSources

HTTPX_CLIENT = httpx.Client


def sources(tmp_path: Path, key: str | None = None) -> WebSources:
    return WebSources(blob_root=tmp_path, registry={}, brave_api_key=key)


def route(monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]) -> None:
    real = HTTPX_CLIENT

    def client(**options: object) -> httpx.Client:
        options.pop("trust_env", None)
        return real(transport=httpx.MockTransport(handler), **options)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)


def test_brave_is_used_when_a_key_is_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"web": {"results": [{"url": "https://a.example/"}, {"url": "https://a.example/"}]}})

    route(monkeypatch, handler)
    assert sources(tmp_path, "secret").search("Zara owner", 5) == ["https://a.example/"]
    [request] = seen
    assert request.url.host == "api.search.brave.com"
    assert request.headers["X-Subscription-Token"] == "secret"


def test_searxng_backs_up_brave_when_its_quota_is_exhausted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.search.brave.com":
            return httpx.Response(429)
        return httpx.Response(200, json={"results": [{"url": "https://b.example/"}]})

    route(monkeypatch, handler)
    assert sources(tmp_path, "secret").search("Zara owner") == ["https://b.example/"]


def test_every_engine_refusing_is_an_outage_not_an_empty_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    route(
        monkeypatch,
        lambda _: httpx.Response(
            200,
            json={"results": [], "unresponsive_engines": [["brave", "too many requests"], ["duckduckgo", "CAPTCHA"]]},
        ),
    )
    with pytest.raises(SourceFetchError, match="Web search is unavailable: CAPTCHA; too many requests"):
        sources(tmp_path).search("Zara owner")


def test_repsol_search_uses_yahoo_when_default_engines_are_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: Repsol's transaction task had zero documents after three default engines refused."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.params.get("engines") == "yahoo":
            return httpx.Response(200, json={"results": [{"url": "https://www.repsol.com/en/transaction"}]})
        return httpx.Response(200, json={"results": [], "unresponsive_engines": [
            ["brave", "too many requests"], ["duckduckgo", "CAPTCHA"], ["google cse", "too many requests"],
        ]})

    route(monkeypatch, handler)
    assert sources(tmp_path).search("Repsol acquisitions") == ["https://www.repsol.com/en/transaction"]
    assert len(seen) == 2
    assert "engines=yahoo" in seen[1]


@given(urls=st.lists(st.sampled_from(["https://a.example/", "https://b.example/", "https://c.example/"]), max_size=20), limit=st.integers(min_value=1, max_value=10))
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_search_results_are_unique_and_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, urls: list[str], limit: int
) -> None:
    route(monkeypatch, lambda _: httpx.Response(200, json={"results": [{"url": url} for url in urls]}))
    assert sources(tmp_path).search("query", limit) == list(dict.fromkeys(urls))[:limit]


def test_a_genuinely_empty_search_is_not_an_outage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    route(monkeypatch, lambda _: httpx.Response(200, json={"results": [], "unresponsive_engines": []}))
    assert sources(tmp_path).search("an unknown name") == []


def test_subscription_discovery_is_preferred_and_filtered_to_public_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    route(monkeypatch, lambda _: pytest.fail("Brave and SearXNG are backups only"))
    web = WebSources(
        blob_root=tmp_path,
        registry={},
        brave_api_key="secret",
        discover=lambda query, limit: ["https://a.example/", "http://127.0.0.1:8001/", "ftp://x"],
    )
    monkeypatch.setattr("nodetrust_sources.web.validate_public_url", _public_only)
    assert web.search("BBVA CEO") == ["https://a.example/"]


def test_a_failing_subscription_search_falls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    route(monkeypatch, lambda _: httpx.Response(200, json={"results": [{"url": "https://b.example/"}]}))

    def broken(query: str, limit: int) -> list[str]:
        raise RuntimeError("CLI quota exhausted")

    web = WebSources(blob_root=tmp_path, registry={}, discover=broken)
    assert web.search("BBVA CEO") == ["https://b.example/"]


def _public_only(url: str) -> tuple[str, str, int]:
    if not url.startswith("https://") or "127.0.0.1" in url:
        raise ValueError("not a public URL")
    return ("a.example", "a.example", 443)
