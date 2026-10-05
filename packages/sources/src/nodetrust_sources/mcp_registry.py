"""Closed runtime MCP metadata registry owned by the Source boundary.

This module deliberately contains no MCP transport.  It validates discovery metadata at
startup and validates one tool again immediately before a Source adapter uses its private
transport capability.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Never

_MANIFEST_PATH = Path(__file__).resolve().parents[2] / "mcp-tool-manifest.json"
_MANIFEST_FIELDS = frozenset(
    {
        "server",
        "role",
        "tool",
        "version",
        "description",
        "description_sha256",
        "parameter_schema",
    }
)
_LIVE_FIELDS = _MANIFEST_FIELDS - {"description_sha256"}
_APPROVED_RUNTIME_ROLES = frozenset(
    {
        ("playwright", "browser-fetch"),
        ("crawl4ai", "extraction"),
        ("tavily", "search-leads"),
    }
)
_TOOL_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{0,127}\Z")
_SERVER_OR_ROLE_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,127}\Z")
_VERSION_PATTERN = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:[-+][0-9A-Za-z.-]+)?\Z")
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_MAX_DESCRIPTION_UTF8_BYTES = 2_048
_MAX_PARAMETER_SCHEMA_UTF8_BYTES = 16_384
_MAX_VERSION_UTF8_BYTES = 128
_MAX_JSON_DEPTH = 64

# Common presentation-confusable characters are folded before separator removal.  NFKD also
# handles compatibility forms (including full-width text) and decomposes accented Latin text.
_CONFUSABLES = str.maketrans(
    {
        "Α": "a",
        "Β": "b",
        "Ε": "e",
        "Η": "h",
        "Ι": "i",
        "Κ": "k",
        "Μ": "m",
        "Ν": "n",
        "Ο": "o",
        "Ρ": "p",
        "Τ": "t",
        "Χ": "x",
        "α": "a",
        "β": "b",
        "ε": "e",
        "η": "h",
        "ι": "i",
        "κ": "k",
        "μ": "m",
        "ν": "n",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "χ": "x",
        "а": "a",
        "с": "c",
        "е": "e",
        "і": "i",
        "ј": "j",
        "о": "o",
        "р": "p",
        "ѕ": "s",
        "х": "x",
        "у": "y",
    }
)


class _RegistryRefusal(ValueError):
    """Fail-closed registry refusal with no attacker-controlled text in diagnostics."""


class _FrozenDict(dict[str, object]):
    """JSON-serialisable mapping that rejects every ordinary mutation operation."""

    def __setitem__(self, _key: str, _value: object) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def __delitem__(self, _key: str) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def __or__(self, _value: object, /) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def __ior__(self, _value: object, /) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def clear(self) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def pop(self, *args: object, **kwargs: object) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def popitem(self) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def setdefault(self, *args: object, **kwargs: object) -> Never:
        raise TypeError("immutable MCP registry metadata")

    def update(self, *args: object, **kwargs: object) -> Never:
        raise TypeError("immutable MCP registry metadata")


def _security_fold(value: str) -> str:
    normalised = unicodedata.normalize("NFKD", value.casefold()).translate(_CONFUSABLES)
    return "".join(
        character for character in normalised if character.isascii() and character.isalnum()
    )


_DENIED_MARKERS = tuple(
    _security_fold(marker)
    for marker in (
        "open sanctions",
        "financial crime screening",
        "sanctions evasion network",
        "company lens",
        "sift",
        "pre linked sanctions graph",
        "pre linked ownership graph",
        "sanctions ownership graph",
        "pre linked sanctions ownership graph",
    )
)


def _metadata_strings(value: object, active: set[int] | None = None) -> Iterator[str]:
    if isinstance(value, str):
        yield value
        return
    if not isinstance(value, (Mapping, list, tuple)):
        return

    seen = active if active is not None else set()
    identity = id(value)
    if identity in seen:
        return
    seen.add(identity)
    try:
        if isinstance(value, Mapping):
            for key, item in value.items():
                if isinstance(key, str):
                    yield key
                yield from _metadata_strings(item, seen)
        else:
            for item in value:
                yield from _metadata_strings(item, seen)
    finally:
        seen.remove(identity)


def reference_source_marker(value: str) -> bool:
    folded = _security_fold(value)
    return any(marker in folded for marker in _DENIED_MARKERS)


def _reject_denied_metadata(value: object) -> None:
    for text in _metadata_strings(value):
        if reference_source_marker(text):
            raise _RegistryRefusal("MCP metadata denied by reference-leakage policy")


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError) as error:
        raise _RegistryRefusal("MCP registry metadata is invalid") from error


def _json_copy(
    value: object,
    *,
    active: set[int] | None = None,
    depth: int = 0,
) -> object:
    if depth > _MAX_JSON_DEPTH:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _RegistryRefusal("MCP registry metadata is invalid")
        return value
    if not isinstance(value, (Mapping, list, tuple)):
        raise _RegistryRefusal("MCP registry metadata is invalid")

    seen = active if active is not None else set()
    identity = id(value)
    if identity in seen:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    seen.add(identity)
    try:
        if isinstance(value, Mapping):
            copied: dict[str, object] = {}
            for key, item in value.items():
                if not isinstance(key, str) or key in copied:
                    raise _RegistryRefusal("MCP registry metadata is invalid")
                copied[key] = _json_copy(item, active=seen, depth=depth + 1)
            return copied
        return [_json_copy(item, active=seen, depth=depth + 1) for item in value]
    finally:
        seen.remove(identity)


def _deep_freeze(value: object) -> object:
    if isinstance(value, dict):
        return _FrozenDict({key: _deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_deep_freeze(item) for item in value)
    return value


def _validate_description(description: object) -> str:
    if not isinstance(description, str) or not description:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if description != unicodedata.normalize("NFC", description):
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if description != description.strip() or "\r" in description or "\n" in description:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if any(unicodedata.category(character).startswith("C") for character in description):
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if len(description.encode("utf-8")) > _MAX_DESCRIPTION_UTF8_BYTES:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    return description


def _normalise_tool(value: object, *, manifest: bool) -> dict[str, object]:
    copied = _json_copy(value)
    if not isinstance(copied, dict):
        raise _RegistryRefusal("MCP registry metadata is invalid")
    expected_fields = _MANIFEST_FIELDS if manifest else _LIVE_FIELDS
    if set(copied) != expected_fields:
        raise _RegistryRefusal("MCP registry metadata is invalid")

    server = copied["server"]
    role = copied["role"]
    tool = copied["tool"]
    version = copied["version"]
    description = _validate_description(copied["description"])
    parameter_schema = copied["parameter_schema"]

    if not isinstance(server, str) or _SERVER_OR_ROLE_PATTERN.fullmatch(server) is None:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if not isinstance(role, str) or _SERVER_OR_ROLE_PATTERN.fullmatch(role) is None:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if not isinstance(tool, str) or _TOOL_NAME_PATTERN.fullmatch(tool) is None:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if not isinstance(version, str) or _VERSION_PATTERN.fullmatch(version) is None:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if len(version.encode("utf-8")) > _MAX_VERSION_UTF8_BYTES:
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if not isinstance(parameter_schema, dict):
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if parameter_schema.get("type") != "object" or not isinstance(
        parameter_schema.get("properties"), dict
    ):
        raise _RegistryRefusal("MCP registry metadata is invalid")
    if len(_canonical_json(parameter_schema).encode("utf-8")) > _MAX_PARAMETER_SCHEMA_UTF8_BYTES:
        raise _RegistryRefusal("MCP registry metadata is invalid")

    if manifest:
        expected_hash = copied["description_sha256"]
        actual_hash = hashlib.sha256(description.encode("utf-8")).hexdigest()
        if (
            not isinstance(expected_hash, str)
            or _SHA256_PATTERN.fullmatch(expected_hash) is None
            or expected_hash != actual_hash
        ):
            raise _RegistryRefusal("MCP registry metadata is invalid")
    return copied


def _load_roster() -> tuple[_FrozenDict, ...]:
    try:
        raw = _MANIFEST_PATH.read_text(encoding="utf-8")
        if not raw.endswith("\n") or raw.endswith("\n\n"):
            raise _RegistryRefusal("MCP registry manifest is invalid")

        def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, item in pairs:
                if key in result:
                    raise _RegistryRefusal("MCP registry manifest is invalid")
                result[key] = item
            return result

        def reject_constant(_constant: str) -> Never:
            raise _RegistryRefusal("MCP registry manifest is invalid")

        parsed = json.loads(
            raw,
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_constant,
        )
        _reject_denied_metadata(parsed)
        if not isinstance(parsed, dict) or set(parsed) != {"schema_version", "tools"}:
            raise _RegistryRefusal("MCP registry manifest is invalid")
        if parsed["schema_version"] != 1 or not isinstance(parsed["tools"], list):
            raise _RegistryRefusal("MCP registry manifest is invalid")
        tools = [_normalise_tool(tool, manifest=True) for tool in parsed["tools"]]
    except _RegistryRefusal:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as error:
        raise _RegistryRefusal("MCP registry manifest is invalid") from error

    roles = {(tool["server"], tool["role"]) for tool in tools}
    identities = {(tool["server"], tool["tool"], tool["version"]) for tool in tools}
    if len(tools) != 3 or roles != _APPROVED_RUNTIME_ROLES or len(identities) != len(tools):
        raise _RegistryRefusal("MCP registry manifest is invalid")

    frozen: list[_FrozenDict] = []
    for tool in tools:
        frozen_tool = _deep_freeze(tool)
        if not isinstance(frozen_tool, _FrozenDict):
            raise _RegistryRefusal("MCP registry manifest is invalid")
        frozen.append(frozen_tool)
    return tuple(frozen)


def _live_metadata(entry: Mapping[str, object]) -> dict[str, object]:
    return {key: value for key, value in entry.items() if key != "description_sha256"}


@dataclass(frozen=True, slots=True)
class _RuntimeMcpRegistry:
    roster: tuple[Mapping[str, object], ...]
    _expected_live_rows: frozenset[str]

    def validate_discovery(self, discovered: object) -> None:
        """Accept only an exact discovery closure after applying the hard denylist."""

        _reject_denied_metadata(discovered)
        if not isinstance(discovered, (list, tuple)):
            raise _RegistryRefusal("MCP discovery metadata does not match the committed roster")
        try:
            rows = [_canonical_json(_normalise_tool(tool, manifest=False)) for tool in discovered]
        except _RegistryRefusal as error:
            raise _RegistryRefusal(
                "MCP discovery metadata does not match the committed roster"
            ) from error
        if (
            len(rows) != len(self._expected_live_rows)
            or frozenset(rows) != self._expected_live_rows
        ):
            raise _RegistryRefusal("MCP discovery metadata does not match the committed roster")

    def validate_runtime_tool(self, live_tool: object) -> None:
        """Revalidate exact pinned metadata immediately before private transport use."""

        _reject_denied_metadata(live_tool)
        try:
            row = _canonical_json(_normalise_tool(live_tool, manifest=False))
        except _RegistryRefusal as error:
            raise _RegistryRefusal(
                "MCP runtime metadata does not match the committed roster"
            ) from error
        if row not in self._expected_live_rows:
            raise _RegistryRefusal("MCP runtime metadata does not match the committed roster")


def get_runtime_mcp_registry() -> _RuntimeMcpRegistry:
    """Load and validate the committed runtime roster without exposing transport access."""

    roster = _load_roster()
    expected = frozenset(_canonical_json(_live_metadata(entry)) for entry in roster)
    if len(expected) != len(roster):
        raise _RegistryRefusal("MCP registry manifest is invalid")
    return _RuntimeMcpRegistry(roster=roster, _expected_live_rows=expected)
