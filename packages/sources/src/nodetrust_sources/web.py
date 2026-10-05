"""Bounded public-web retrieval and SearXNG discovery behind the Source boundary."""

from __future__ import annotations

import copy
import hashlib
import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from uuid import NAMESPACE_URL, uuid4, uuid5

from .adapters.m1 import create_m1_source
from .blob_store import ContentAddressedBlobStore
from .http_identity import source_user_agent
from .mcp_registry import reference_source_marker
from .policy import ClockBoundary, admit_source

MAX_BYTES = 2 * 1024 * 1024
DENIED_HOSTS = ("opensanctions.org",)


def validate_public_url(url: str) -> tuple[str, str, int]:
    value = urlsplit(url)
    host = value.hostname or ""
    if value.scheme not in {"https", "http"} or not host or value.username or value.password:
        raise ValueError("Sources must be public HTTP(S) URLs without credentials")
    if value.fragment or value.port not in {None, 80, 443}:
        raise ValueError("Source fragments and nonstandard ports are not supported")
    if reference_source_marker(host) or any(
        host == denied or host.endswith("." + denied) for denied in DENIED_HOSTS
    ):
        raise ValueError("Reference-only source is not eligible for research")
    if host in {"localhost", "metadata.google.internal"} or host.endswith((".local", ".internal")):
        raise ValueError("Private source addresses are forbidden")
    port = value.port or (443 if value.scheme == "https" else 80)
    addresses = {str(row[4][0]) for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("Source hostname must resolve exclusively to public addresses")
    return host, sorted(addresses)[0], port


def public_get(url: str, *, timeout: float = 15, redirects: int = 4) -> tuple[bytes, str]:
    """Pin the validated address for each hop, retaining hostname TLS verification."""
    for _ in range(redirects + 1):
        user_agent = source_user_agent(url)
        host, address, port = validate_public_url(url)
        parsed = urlsplit(url)
        connection = http.client.HTTPConnection(address, port, timeout=timeout)
        connection.connect()
        if parsed.scheme == "https":
            connection.sock = ssl.create_default_context().wrap_socket(
                connection.sock, server_hostname=host
            )
        try:
            connection.request(
                "GET",
                parsed.path + ("?" + parsed.query if parsed.query else "") or "/",
                headers={
                    "Host": host,
                    "User-Agent": user_agent,
                    "Accept-Encoding": "identity",
                },
            )
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                target = response.getheader("Location")
                if not target:
                    raise ValueError("Redirect has no location")
                destination = urljoin(url, target)
                if urlsplit(destination).hostname != host:
                    raise ValueError("Cross-origin redirect requires a separately admitted source")
                url = destination
                continue
            if response.status != 200:
                raise SourceFetchError("http_error", f"Source returned HTTP {response.status}")
            content = response.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES:
                raise ValueError("Source exceeds the document size limit")
            return content, response.getheader("Content-Type", "text/plain").split(";")[0]
        finally:
            connection.close()
    raise ValueError("Source exceeded the redirect limit")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0
        self.published: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1
        attributes = dict(attrs)
        if tag == "meta" and (attributes.get("property") or attributes.get("name")) in {
            "article:published_time",
            "datePublished",
            "date",
            "DC.date.issued",
        }:
            raw = attributes.get("content")
            if raw:
                try:
                    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    if value.tzinfo is not None:
                        self.published = value.isoformat()
                except ValueError:
                    pass

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data: str) -> None:
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


class SourceFetchError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def check_robots(url: str) -> None:
    host, _, _ = validate_public_url(url)
    robots_url = f"{urlsplit(url).scheme}://{host}/robots.txt"
    try:
        robots_bytes, _ = public_get(robots_url)
    except ValueError as error:
        if "HTTP 404" not in str(error):
            raise
    else:
        robots = RobotFileParser()
        robots.parse(robots_bytes.decode("utf-8", errors="replace").splitlines())
        if not robots.can_fetch("NodeTrust", url):
            raise SourceFetchError(
                "robots_disallowed", "The website’s robots policy disallows retrieval"
            )


def _public_link(url: str) -> bool:
    try:
        validate_public_url(url)
    except Exception:
        return False
    return True


class WebSources:
    def __init__(
        self,
        *,
        blob_root: Path,
        registry: Mapping[str, Mapping[str, object]],
        searxng_url: str = "http://127.0.0.1:8088",
        source_lookup: Callable[[str], dict[str, Any] | None] | None = None,
        brave_api_key: str | None = None,
        discover: Callable[[str, int], list[str]] | None = None,
    ) -> None:
        self.blobs = ContentAddressedBlobStore(blob_root)
        self.registry = registry
        self.source_lookup = source_lookup
        self.searxng_url = searxng_url.rstrip("/")
        self.brave_api_key = brave_api_key or None
        self.discover = discover
        self.last_request: dict[str, float] = {}

    def search(self, query: str, limit: int = 10) -> list[str]:
        """Discovery only: results are leads, and every document still enters through fetch."""
        preferred_failure = ""
        if self.discover is not None:
            try:
                found = [url for url in self.discover(query, limit) if _public_link(url)]
                if found:
                    return list(dict.fromkeys(found))[:limit]
            except Exception as error:
                # The subscription CLI is a preferred route, not the only one; if the backups
                # also fail, the reason it failed is part of the outage.
                preferred_failure = f" Claude web search also failed ({error})."
        if self.brave_api_key:
            try:
                return self._brave(query, limit)
            except SourceFetchError:
                pass  # Quota or outage: the local metasearch is the declared backup.
        try:
            return self._searxng(query, limit)
        except SourceFetchError as error:
            if preferred_failure and error.code == "search_unavailable":
                raise SourceFetchError(error.code, str(error) + preferred_failure) from None
            raise

    def _brave(self, query: str, limit: int) -> list[str]:
        import httpx

        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
            response = client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query[:400], "count": max(1, min(20, limit))},
                headers={
                    "Accept": "application/json",
                    "X-Subscription-Token": cast(str, self.brave_api_key),
                },
            )
        if response.status_code != 200:
            raise SourceFetchError(
                "search_unavailable", f"Brave Search returned HTTP {response.status_code}"
            )
        rows = response.json().get("web", {}).get("results", [])
        return list(dict.fromkeys(str(row["url"]) for row in rows if row.get("url")))[:limit]

    def _searxng(self, query: str, limit: int) -> list[str]:
        # Only this configured discovery endpoint may be local; source URLs never may.
        import httpx

        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
            response = client.get(
                self.searxng_url + "/search?" + urlencode({"q": query, "format": "json"})
            )
            response.raise_for_status()
            data = response.json()
            blocked = data.get("unresponsive_engines") or []
            if not data.get("results") and blocked:
                # The default engines can all be rate-limited while Yahoo still answers.
                # This is discovery only; each returned page still enters through Source.fetch.
                try:
                    backup = client.get(
                        self.searxng_url
                        + "/search?"
                        + urlencode({"q": query, "format": "json", "engines": "yahoo"})
                    )
                    backup.raise_for_status()
                    backup_data = backup.json()
                    if backup_data.get("results"):
                        data = backup_data
                except (httpx.HTTPError, ValueError):
                    pass  # Report the original engines' actionable outage below.
        results = list(
            dict.fromkeys(str(row["url"]) for row in data.get("results", []) if row.get("url"))
        )[:limit]
        if not results and blocked:
            # Every engine refusing (rate limits, CAPTCHAs) is an outage, not "no results".
            reasons = sorted({str(item[1]) for item in blocked if len(item) > 1})
            raise SourceFetchError(
                "search_unavailable",
                "Web search is unavailable: " + "; ".join(reasons)
                + ". Configure a Brave Search API key or retry later.",
            )
        return results

    def fetch(self, request: Mapping[str, object], world_clock: Mapping[str, object]) -> object:
        url = str(request["url"])
        host, _, _ = validate_public_url(url)
        source = self.source_lookup(host) if self.source_lookup else self.registry.get(host)
        clock = ClockBoundary.from_mapping(world_clock)
        preview_only = source is None and request.get("purpose") == "preview"
        if source is None and not preview_only:
            raise SourceFetchError(
                "source_policy_missing",
                "This source is available for research previews but needs an approved source policy before database ingestion: "
                + host,
            )
        delay = max(0.0, 1.0 - (time.monotonic() - self.last_request.get(host, 0)))
        if delay:
            time.sleep(delay)
        self.last_request[host] = time.monotonic()
        check_robots(url)
        if source is not None:
            source = copy.deepcopy(dict(source))
            legal = cast(dict[str, Any], source["legal"])
            if legal["robots"]["state"] == "unknown":
                checked_at = datetime.now(UTC).isoformat()
                # Preserve the actual robots observation in an immutable source snapshot.
                # Independence stays tied to the publisher, never to the snapshot UUID.
                source["source_id"] = str(
                    uuid5(
                        NAMESPACE_URL,
                        str(source["source_id"]) + ":robots:" + checked_at,
                    )
                )
                independence = cast(dict[str, Any], source["independence"])
                independence["origin_source_ids"] = [source["source_id"]]
                legal["robots"] = {
                    "state": "respected",
                    "checked_at": checked_at,
                    "user_agent": source_user_agent(url),
                    "unknown_reason": None,
                }
            admit_source(source, adapter_id="web-fetch", clock=clock)
        content, media_type = public_get(url)
        expected = request.get("expected_sha256")
        if expected and hashlib.sha256(content).hexdigest() != str(expected).removeprefix(
            "sha256:"
        ):
            raise ValueError("Source content differs from the retained manifest digest")
        raw_text = content.decode("utf-8", errors="replace")
        text = raw_text
        parser = _Text()
        if "html" in media_type:
            parser.feed(text)
            text = "\n".join(parser.parts)
        elif not media_type.endswith(("+json", "+xml")) and media_type not in {
            "application/json",
            "text/plain",
            "text/csv",
            "application/xml",
            "text/xml",
        }:
            raise SourceFetchError(
                "unsupported_media", "Unsupported document media type: " + media_type
            )
        if request.get("published_at") and not expected:
            raise ValueError("Manifest publication time requires a matching content digest")
        published = request.get("published_at") or parser.published
        clock.require_available(published)
        if preview_only:
            digest = "sha256:" + hashlib.sha256(content).hexdigest()
            return {
                "document": {
                    "document_id": str(uuid5(NAMESPACE_URL, url)),
                    "document_version_id": str(uuid5(NAMESPACE_URL, url + digest)),
                    "content_digest": digest,
                    "blob_ref": self.blobs.preserve(digest, content),
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "published_at": published,
                    "published_at_unknown_reason": None
                    if published
                    else "Publication time not supplied by the source",
                },
                "text": text,
                "raw_text": raw_text,
                "url": url,
                "source": None,
                "preview_only": True,
                "ingestion_blocker": "No retention approval configured for this website: " + host,
                "text_digest": hashlib.sha256(text.encode()).hexdigest(),
            }
        assert source is not None
        raw = {
            "document_id": str(uuid5(NAMESPACE_URL, url)),
            "locator": url,
            "content": content,
            "published_at": published,
            "published_at_unknown_reason": None
            if published
            else "Publication time not supplied by the source",
            "valid_from": None,
            "valid_to": None,
            "media_type": media_type,
            "charset": "utf-8",
            "parser_version": "public-web-v1",
        }
        boundary = create_m1_source(
            adapter_id="web-fetch",
            source=source,
            retrieve=lambda _: raw,
            preserve=self.blobs.preserve,
            acquire_rate_limit=lambda _: True,
        )
        document = cast(
            dict[str, Any], boundary.fetch({"request_id": str(uuid4()), "url": url}, world_clock)
        )
        return {
            "document": document,
            "text": text,
            "raw_text": raw_text,
            "source": dict(source),
            "url": url,
            "text_digest": hashlib.sha256(text.encode()).hexdigest(),
        }
