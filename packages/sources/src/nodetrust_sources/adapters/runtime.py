"""Concrete MIL-1 retrieval adapters composed behind the Source port.

Transport remains injected so this module owns request construction and safety policy,
not a vendor HTTP client.  The shared Source boundary still owns admission, WorldClock
enforcement, preservation, and DocumentVersion construction.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import SplitResult, urlsplit
from uuid import NAMESPACE_URL, uuid5

from ..http_identity import source_user_agent
from ..port import Source, SourceRefusal, SourceRefusalReason
from .m1 import Preserve, create_m1_source

_GLEIF_BASE_URL: Final = "https://api.gleif.org/api/v1/lei-records"
_LEI: Final = re.compile(r"^[A-Z0-9]{20}$")
_DEFAULT_MAX_RESPONSE_BYTES: Final = 1_048_576


@dataclass(frozen=True, slots=True)
class _SyntheticRetriever:
    fixture_root: Path
    max_response_bytes: int

    def __call__(self, request: Mapping[str, object]) -> Mapping[str, object]:
        fixture_path = _required_string(request.get("fixture_path"), label="fixture_path")
        locator = _required_string(request.get("locator"), label="locator")
        relative_path = Path(fixture_path)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise SourceRefusal(
                SourceRefusalReason.SOURCE_INELIGIBLE,
                "synthetic fixture_path must remain beneath the configured fixture root",
            )

        root = self.fixture_root.resolve()
        candidate = self.fixture_root / relative_path
        if self.fixture_root.is_symlink() or candidate.is_symlink():
            raise SourceRefusal(
                SourceRefusalReason.SOURCE_INELIGIBLE,
                "synthetic fixture paths cannot traverse symbolic links",
            )
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except (FileNotFoundError, OSError, ValueError) as error:
            raise SourceRefusal(
                SourceRefusalReason.SOURCE_INELIGIBLE,
                "synthetic fixture does not resolve beneath the configured fixture root",
            ) from error
        if not resolved.is_file():
            raise SourceRefusal(
                SourceRefusalReason.SOURCE_INELIGIBLE,
                "synthetic fixture must be a regular file",
            )

        try:
            with resolved.open("rb") as fixture:
                content = fixture.read(self.max_response_bytes + 1)
        except SourceRefusal:
            raise
        except OSError as error:
            raise SourceRefusal(
                SourceRefusalReason.TRANSPORT_FAILURE,
                f"synthetic fixture read failed for {fixture_path}: {error}",
            ) from error
        if len(content) > self.max_response_bytes:
            raise _response_too_large(self.max_response_bytes)

        published_at = _optional_string(request.get("published_at"), label="published_at")
        return {
            "document_id": _required_string(request.get("document_id"), label="document_id"),
            "locator": locator,
            "content": content,
            "published_at": published_at,
            "published_at_unknown_reason": (
                None
                if published_at is not None
                else "The deterministic fixture supplied no publication timestamp."
            ),
            "valid_from": _optional_string(request.get("valid_from"), label="valid_from"),
            "valid_to": _optional_string(request.get("valid_to"), label="valid_to"),
            "media_type": _required_string(request.get("media_type"), label="media_type"),
            "charset": _optional_string(request.get("charset"), label="charset"),
            "parser_version": "synthetic-file-1.0.0",
        }


@dataclass(frozen=True, slots=True)
class _HttpRetriever:
    adapter_id: str
    transport: Callable[..., Mapping[str, object]]
    approved_origins: frozenset[str]
    max_response_bytes: int

    def __call__(self, request: Mapping[str, object]) -> Mapping[str, object]:
        locator, headers = self._request(request)
        try:
            response = self.transport(
                locator,
                headers=headers,
                max_response_bytes=self.max_response_bytes,
            )
        except Exception as error:
            raise SourceRefusal(
                SourceRefusalReason.TRANSPORT_FAILURE,
                f"transport failure for {locator}: {type(error).__name__}: {error}",
            ) from error
        if not isinstance(response, Mapping):
            raise SourceRefusal(
                SourceRefusalReason.TRANSPORT_FAILURE,
                f"transport failure for {locator}: response was not a mapping",
            )

        status_code = response.get("status_code")
        if (
            isinstance(status_code, bool)
            or not isinstance(status_code, int)
            or not 200 <= status_code < 300
        ):
            raise SourceRefusal(
                SourceRefusalReason.TRANSPORT_FAILURE,
                f"transport failure for {locator}: HTTP status {status_code!r}",
            )
        content = response.get("content")
        if not isinstance(content, bytes):
            raise SourceRefusal(
                SourceRefusalReason.TRANSPORT_FAILURE,
                f"transport failure for {locator}: response content was not bytes",
            )
        if len(content) > self.max_response_bytes:
            raise _response_too_large(self.max_response_bytes)

        published_at = _optional_string(response.get("published_at"), label="published_at")
        published_unknown = _optional_string(
            response.get("published_at_unknown_reason"),
            label="published_at_unknown_reason",
        )
        if published_at is None and published_unknown is None:
            published_unknown = "The public response supplied no publication timestamp."
        return {
            "document_id": str(uuid5(NAMESPACE_URL, locator)),
            "locator": locator,
            "content": content,
            "published_at": published_at,
            "published_at_unknown_reason": published_unknown,
            "valid_from": _optional_string(response.get("valid_from"), label="valid_from"),
            "valid_to": _optional_string(response.get("valid_to"), label="valid_to"),
            "media_type": _required_string(response.get("media_type"), label="media_type"),
            "charset": _optional_string(response.get("charset"), label="charset"),
            "parser_version": "raw-http-1.0.0",
        }

    def _request(self, request: Mapping[str, object]) -> tuple[str, Mapping[str, str]]:
        if self.adapter_id == "gleif":
            lei = _required_string(request.get("lei"), label="lei").strip().upper()
            if _LEI.fullmatch(lei) is None:
                raise SourceRefusal(
                    SourceRefusalReason.SOURCE_INELIGIBLE,
                    "GLEIF lei must be a 20-character alphanumeric identifier",
                )
            resource = _required_string(request.get("resource"), label="resource")
            if resource == "identity":
                locator = f"{_GLEIF_BASE_URL}/{lei}"
            elif resource == "direct_parent":
                locator = f"{_GLEIF_BASE_URL}/{lei}/direct-parent-relationship"
            else:
                raise SourceRefusal(
                    SourceRefusalReason.SOURCE_INELIGIBLE,
                    f"unsupported GLEIF resource {resource!r}",
                )
            return locator, {
                "Accept": "application/vnd.api+json",
                "User-Agent": source_user_agent(locator),
            }

        locator = _required_string(request.get("locator"), label="locator")
        origin = _origin(locator)
        if origin not in self.approved_origins:
            raise SourceRefusal(
                SourceRefusalReason.SOURCE_INELIGIBLE,
                f"web origin {origin!r} is not in the approved Source allowlist",
            )
        return locator, {
            "Accept": "application/json" if self.adapter_id == "web-search" else "*/*",
            "User-Agent": source_user_agent(locator),
        }


def create_runtime_source(
    *,
    adapter_id: str,
    source: Mapping[str, object],
    preserve: Preserve,
    acquire_rate_limit: Callable[[str], bool],
    fixture_root: Path | None = None,
    http_transport: Callable[..., Mapping[str, object]] | None = None,
    approved_web_origins: Collection[str] = (),
    max_response_bytes: int = _DEFAULT_MAX_RESPONSE_BYTES,
) -> Source:
    """Compose one concrete, capability-minimal MIL-1 Source adapter."""

    if adapter_id not in {"gleif", "synthetic", "web-fetch", "web-search"}:
        raise ValueError(f"unsupported runtime source adapter: {adapter_id!r}")
    if (
        isinstance(max_response_bytes, bool)
        or not isinstance(max_response_bytes, int)
        or max_response_bytes <= 0
    ):
        raise ValueError("max_response_bytes must be a positive integer")

    if adapter_id == "synthetic":
        if fixture_root is None:
            raise ValueError("fixture_root is required for the synthetic runtime source")
        retrieve: Callable[[Mapping[str, object]], Mapping[str, object]] = _SyntheticRetriever(
            fixture_root=Path(fixture_root),
            max_response_bytes=max_response_bytes,
        )
    else:
        if http_transport is None:
            raise ValueError(f"http_transport is required for the {adapter_id} runtime source")
        approved_origins = frozenset(
            _configured_origin(value) for value in approved_web_origins
        )
        if adapter_id.startswith("web-") and not approved_origins:
            raise ValueError("approved_web_origins is required for web runtime sources")
        retrieve = _HttpRetriever(
            adapter_id=adapter_id,
            transport=http_transport,
            approved_origins=approved_origins,
            max_response_bytes=max_response_bytes,
        )

    return create_m1_source(
        adapter_id=adapter_id,
        source=source,
        retrieve=retrieve,
        preserve=preserve,
        acquire_rate_limit=acquire_rate_limit,
    )


def _configured_origin(value: object) -> str:
    origin = _required_string(value, label="approved_web_origin")
    parsed = urlsplit(origin)
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("approved web origins cannot contain a path, query, or fragment")
    return _origin_parts(parsed)


def _origin(locator: str) -> str:
    return _origin_parts(urlsplit(locator))


def _origin_parts(parsed: SplitResult) -> str:
    if parsed.scheme.casefold() != "https" or parsed.hostname is None:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "web locators and approved origins must use absolute HTTPS URLs",
        )
    if parsed.username is not None or parsed.password is not None:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "web locators cannot contain credentials",
        )
    host = parsed.hostname.casefold()
    try:
        port = parsed.port
    except ValueError as error:
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "web locator contains an invalid port",
        ) from error
    authority = host if port in {None, 443} else f"{host}:{port}"
    return f"https://{authority}"


def _required_string(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            f"{label} must be a nonblank string",
        )
    return value


def _optional_string(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    return _required_string(value, label=label)


def _response_too_large(max_response_bytes: int) -> SourceRefusal:
    return SourceRefusal(
        SourceRefusalReason.RESPONSE_TOO_LARGE,
        f"response exceeds configured maximum of {max_response_bytes} bytes",
    )
