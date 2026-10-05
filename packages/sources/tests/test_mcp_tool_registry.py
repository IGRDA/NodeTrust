"""Fitness tests for the Source-owned runtime MCP tool registry.

These tests intentionally exercise only the narrow public registry capability.  Runtime
MCP transport belongs behind the Source port; callers may validate discovered metadata,
but they may not obtain a raw MCP client from ``nodetrust_sources``.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import inspect
import json
import operator
import re
import unicodedata
from collections.abc import Callable, Mapping, MutableMapping
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = PACKAGE_ROOT / "mcp-tool-manifest.json"

APPROVED_RUNTIME_ROLES = {
    ("playwright", "browser-fetch"),
    ("crawl4ai", "extraction"),
    ("tavily", "search-leads"),
}
MANIFEST_TOOL_FIELDS = {
    "server",
    "role",
    "tool",
    "version",
    "description",
    "description_sha256",
    "parameter_schema",
}
MAX_DESCRIPTION_UTF8_BYTES = 2_048
MAX_PARAMETER_SCHEMA_UTF8_BYTES = 16_384
MAX_VERSION_UTF8_BYTES = 128
VERSION_PATTERN = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:[-+][0-9A-Za-z.-]+)?\Z")
TOOL_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{0,127}\Z")
DIRECT_MCP_IMPORT_ROOTS = {
    "crawl4ai",
    "fastmcp",
    "mcp",
    "playwright",
    "tavily",
}
PUBLIC_TRANSPORT_NAMES = {
    "call_mcp_tool",
    "connect_mcp",
    "discover_mcp_tools",
    "invoke_mcp_tool",
    "mcp_client",
    "mcp_transport",
}


JsonObject = dict[str, object]


def _reject_duplicate_json_keys(pairs: list[tuple[str, object]]) -> JsonObject:
    result: JsonObject = {}
    for key, value in pairs:
        if key in result:
            raise AssertionError(f"duplicate JSON key in MCP manifest: {key}")
        result[key] = value
    return result


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _load_manifest() -> JsonObject:
    assert MANIFEST_PATH.is_file(), (
        "INV-092 requires the immutable Source-owned MCP manifest at "
        "packages/sources/mcp-tool-manifest.json"
    )
    raw = MANIFEST_PATH.read_text(encoding="utf-8")
    assert raw.endswith("\n"), "the committed MCP manifest must end with one newline"
    parsed = json.loads(raw, object_pairs_hook=_reject_duplicate_json_keys)
    assert isinstance(parsed, dict), "the MCP tool manifest must be a JSON object"
    return cast(JsonObject, parsed)


def _manifest_tools(manifest: Mapping[str, object]) -> list[JsonObject]:
    assert set(manifest) == {"schema_version", "tools"}, (
        "the MCP manifest has an unrecognised top-level field"
    )
    assert manifest["schema_version"] == 1
    tools = manifest["tools"]
    assert isinstance(tools, list), "manifest.tools must be a JSON array"
    assert tools, "the approved runtime MCP roster must not be empty"
    assert all(isinstance(tool, dict) for tool in tools)
    return cast(list[JsonObject], tools)


def _source_registry() -> object:
    source_api = importlib.import_module("nodetrust_sources")
    factory = getattr(source_api, "get_runtime_mcp_registry", None)
    assert callable(factory), (
        "the Source public API must expose get_runtime_mcp_registry() as its narrow "
        "runtime MCP validation capability"
    )
    signature = inspect.signature(factory)
    assert not signature.parameters, (
        "get_runtime_mcp_registry() must load the committed roster and may not accept an "
        "alternate manifest or transport"
    )
    return cast(Callable[[], object], factory)()


def _registry_roster(registry: object) -> tuple[Mapping[str, object], ...]:
    roster = getattr(registry, "roster", None)
    assert isinstance(roster, tuple), "the runtime MCP roster must be an immutable tuple"
    assert all(isinstance(entry, Mapping) for entry in roster)
    return cast(tuple[Mapping[str, object], ...], roster)


def _live_metadata(tools: list[JsonObject]) -> list[JsonObject]:
    return [
        {key: deepcopy(value) for key, value in tool.items() if key != "description_sha256"}
        for tool in tools
    ]


def _validator(registry: object, method_name: str) -> Callable[[object], object]:
    method = getattr(registry, method_name, None)
    assert callable(method), f"runtime MCP registry must provide {method_name}()"
    return cast(Callable[[object], object], method)


def _assert_denied(action: Callable[[], object]) -> None:
    with pytest.raises(Exception) as caught:  # noqa: BLE001 - boundary must fail closed
        action()
    message = str(caught.value).casefold()
    assert "denied" in message or "forbidden" in message or "reference" in message, (
        "denied MCP metadata must be identified as a denylist/reference-leakage refusal, "
        "not merely as generic roster drift"
    )


def _unicode_alias(base: str, *, fullwidth: bool, separator: str, upper: bool) -> str:
    words = base.split(" ")
    rendered = separator.join(words)
    rendered = rendered.upper() if upper else rendered.lower()
    if not fullwidth:
        return rendered
    return "".join(
        chr(ord(character) + 0xFEE0) if "!" <= character <= "~" else character
        for character in rendered
    )


@st.composite
def _denied_aliases(draw: st.DrawFn) -> str:
    base = draw(
        st.sampled_from(
            (
                "open sanctions",
                "financial crime screening",
                "sanctions evasion network",
                "company lens",
                "sift",
                "pre linked sanctions graph",
                "pre linked ownership graph",
            )
        )
    )
    alias = _unicode_alias(
        base,
        fullwidth=draw(st.booleans()),
        separator=draw(st.sampled_from(("", " ", "-", "_", "\u00a0", "\u2011"))),
        upper=draw(st.booleans()),
    )
    if draw(st.booleans()):
        alias = "\u200b".join(alias)
    return alias


def test_inv_091_runtime_roster_contains_only_source_approved_roles() -> None:
    """The Producer runtime has exactly the three accepted Source MCP roles."""
    tools = _manifest_tools(_load_manifest())

    actual_roles = {(tool.get("server"), tool.get("role")) for tool in tools}
    assert actual_roles == APPROVED_RUNTIME_ROLES

    identities = [(tool.get("server"), tool.get("tool"), tool.get("version")) for tool in tools]
    assert len(identities) == len(set(identities)), (
        "a concrete MCP server/tool/version may occur exactly once"
    )


@given(denied_alias=_denied_aliases())
@settings(
    deadline=None,
    max_examples=80,
    suppress_health_check=(HealthCheck.too_slow,),
)
def test_inv_091_discovery_rejects_denied_metadata_after_unicode_normalization(
    denied_alias: str,
) -> None:
    """Aliases, casing and Unicode presentation cannot hide reference leakage."""
    registry = _source_registry()
    tools = _manifest_tools(_load_manifest())
    discovered = _live_metadata(tools)
    discovered[0]["server"] = denied_alias

    validate_discovery = _validator(registry, "validate_discovery")
    _assert_denied(lambda: validate_discovery(discovered))


@pytest.mark.parametrize(
    "field,denied_value",
    (
        ("description", "Fetch data from OpenSanctions"),
        ("description", "Query a PRE-LINKED SANCTIONS/OWNERSHIP graph"),
        (
            "parameter_schema",
            {
                "type": "object",
                "properties": {
                    "entity": {
                        "type": "string",
                        "description": "Company\u200bLens entity identifier",
                    }
                },
            },
        ),
    ),
)
def test_inv_091_denylist_scans_all_server_tool_metadata(
    field: str,
    denied_value: object,
) -> None:
    """Poisoned descriptions and schemas cannot smuggle reference products in."""
    registry = _source_registry()
    tools = _manifest_tools(_load_manifest())
    discovered = _live_metadata(tools)
    discovered[0][field] = denied_value

    validate_discovery = _validator(registry, "validate_discovery")
    _assert_denied(lambda: validate_discovery(discovered))


def test_inv_091_research_adapters_cannot_import_runtime_mcp_clients() -> None:
    """Only Source code may own runtime MCP clients; research adapters use the port."""
    violations: list[str] = []
    packages_root = REPO_ROOT / "packages"
    for path in sorted(packages_root.glob("*/src/**/adapters/**/*.py")):
        if PACKAGE_ROOT in path.parents:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported_modules: list[str] = []
            if isinstance(node, ast.Import):
                imported_modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_modules.append(node.module)
            for module in imported_modules:
                if module.split(".", maxsplit=1)[0].casefold() in DIRECT_MCP_IMPORT_ROOTS:
                    violations.append(f"{path.relative_to(REPO_ROOT)} imports {module}")

    assert not violations, (
        "runtime MCP must remain behind the Source port; direct adapter imports found: "
        + "; ".join(violations)
    )


def test_inv_092_committed_manifest_hashes_canonical_bounded_metadata() -> None:
    """Each accepted tool pins canonical, bounded metadata and its description hash."""
    tools = _manifest_tools(_load_manifest())

    for tool in tools:
        assert set(tool) == MANIFEST_TOOL_FIELDS
        server = tool["server"]
        role = tool["role"]
        tool_name = tool["tool"]
        version = tool["version"]
        description = tool["description"]
        expected_hash = tool["description_sha256"]
        parameter_schema = tool["parameter_schema"]

        assert isinstance(server, str) and server == server.casefold()
        assert isinstance(role, str) and role == role.casefold()
        assert isinstance(tool_name, str) and TOOL_NAME_PATTERN.fullmatch(tool_name)
        assert isinstance(version, str) and VERSION_PATTERN.fullmatch(version)
        assert len(version.encode("utf-8")) <= MAX_VERSION_UTF8_BYTES

        assert isinstance(description, str) and description
        assert description == unicodedata.normalize("NFC", description)
        assert description == description.strip()
        assert "\r" not in description and "\n" not in description
        assert not any(unicodedata.category(character).startswith("C") for character in description)
        assert len(description.encode("utf-8")) <= MAX_DESCRIPTION_UTF8_BYTES

        assert isinstance(expected_hash, str)
        assert re.fullmatch(r"[0-9a-f]{64}", expected_hash)
        actual_hash = hashlib.sha256(description.encode("utf-8")).hexdigest()
        assert expected_hash == actual_hash

        assert isinstance(parameter_schema, dict)
        assert parameter_schema.get("type") == "object"
        assert isinstance(parameter_schema.get("properties"), dict)
        canonical_schema = _canonical_json(parameter_schema)
        assert len(canonical_schema.encode("utf-8")) <= MAX_PARAMETER_SCHEMA_UTF8_BYTES


def test_inv_092_registry_and_manifest_have_exact_immutable_closure() -> None:
    """The in-memory roster neither adds to nor omits from the checked artifact."""
    tools = _manifest_tools(_load_manifest())
    registry = _source_registry()
    roster = _registry_roster(registry)

    manifest_rows = sorted(_canonical_json(tool) for tool in tools)
    roster_rows = sorted(_canonical_json(dict(entry)) for entry in roster)
    assert roster_rows == manifest_rows
    assert len(roster_rows) == len(set(roster_rows)), "runtime roster contains a duplicate"

    first = roster[0]
    with pytest.raises(TypeError):
        operator.setitem(
            cast(MutableMapping[str, object], first),
            "description",
            "poisoned after startup",
        )
    parameter_schema = first["parameter_schema"]
    assert isinstance(parameter_schema, Mapping)
    with pytest.raises(TypeError):
        operator.setitem(
            cast(MutableMapping[str, object], parameter_schema),
            "x-poisoned",
            True,
        )


@pytest.mark.parametrize(
    "mutation",
    ("missing", "extra", "duplicate", "description", "schema", "version", "tool"),
)
def test_inv_092_discovery_fails_closed_on_roster_or_metadata_drift(
    mutation: str,
) -> None:
    """Discovery accepts exact closure and refuses every relevant kind of drift."""
    registry = _source_registry()
    tools = _manifest_tools(_load_manifest())
    discovered = _live_metadata(tools)
    validate_discovery = _validator(registry, "validate_discovery")

    validate_discovery(deepcopy(discovered))

    if mutation == "missing":
        del discovered[-1]
    elif mutation == "extra":
        extra = deepcopy(discovered[0])
        extra["server"] = "unregistered-server"
        discovered.append(extra)
    elif mutation == "duplicate":
        discovered.append(deepcopy(discovered[0]))
    elif mutation == "description":
        discovered[0]["description"] = f"{discovered[0]['description']} changed"
    elif mutation == "schema":
        schema = cast(JsonObject, discovered[0]["parameter_schema"])
        schema["x-drift"] = True
    elif mutation == "version":
        discovered[0]["version"] = "999.999.999"
    elif mutation == "tool":
        discovered[0]["tool"] = f"{discovered[0]['tool']}.unregistered"

    with pytest.raises(Exception):  # noqa: BLE001 - any drift must fail closed
        validate_discovery(discovered)


@pytest.mark.parametrize("mutation", ("description", "schema", "version", "tool"))
def test_inv_092_runtime_revalidation_fails_closed_on_metadata_drift(
    mutation: str,
) -> None:
    """A tool accepted at discovery is checked again immediately before use."""
    registry = _source_registry()
    tools = _manifest_tools(_load_manifest())
    live_tool = _live_metadata(tools)[0]
    validate_runtime_tool = _validator(registry, "validate_runtime_tool")

    validate_runtime_tool(deepcopy(live_tool))

    if mutation == "description":
        live_tool["description"] = f"{live_tool['description']} changed between sessions"
    elif mutation == "schema":
        schema = cast(JsonObject, live_tool["parameter_schema"])
        schema["x-poisoned"] = True
    elif mutation == "version":
        live_tool["version"] = "999.999.999"
    elif mutation == "tool":
        live_tool["tool"] = f"{live_tool['tool']}.poisoned"

    with pytest.raises(Exception):  # noqa: BLE001 - any runtime drift must fail closed
        validate_runtime_tool(live_tool)


def test_inv_092_public_api_exposes_validator_not_mcp_transport() -> None:
    """Consumers receive validation, never a raw MCP invocation capability."""
    source_api = importlib.import_module("nodetrust_sources")
    registry = _source_registry()

    public_names = {
        name.casefold() for name in getattr(source_api, "__all__", ()) if isinstance(name, str)
    }
    assert "get_runtime_mcp_registry" in public_names
    assert public_names.isdisjoint(PUBLIC_TRANSPORT_NAMES)

    registry_names = {name.casefold() for name in dir(registry) if not name.startswith("_")}
    assert {"roster", "validate_discovery", "validate_runtime_tool"} <= registry_names
    assert registry_names.isdisjoint(PUBLIC_TRANSPORT_NAMES)
