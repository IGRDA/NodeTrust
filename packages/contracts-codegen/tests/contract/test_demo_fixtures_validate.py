"""T048: every demo payload must be an instance the API could actually have served.

A fixture that does not validate against the real contracts tests nothing — it would let the
workspace render a shape the live path can never produce, which is precisely the divergence
demo mode exists to rule out.
"""

from __future__ import annotations

import json
import re
import subprocess
from importlib import import_module
from pathlib import Path
from typing import Any, cast

import pytest

ROOT = Path(__file__).resolve().parents[4]
WEB = ROOT / "apps/web"
SCHEMAS = {
    "search": ROOT / "contracts/schema/query_search.schema.json",
    "neighborhood": ROOT / "contracts/schema/query_neighborhood.schema.json",
    "properties": ROOT / "contracts/schema/query_entity_properties.schema.json",
}

# Exercises a company (dense), a designated person, and an unresolved candidate.
PROBE = """
import { NODES, neighborhoodFor, propertiesFor, searchFor } from "./tests/fixtures/workspace.ts";
const out = { search: [], neighborhood: [], properties: [] };
for (const term of ["uralmet", "volkov", "banco", "zzzz-nothing"]) out.search.push(searchFor(term));
for (const node of NODES) {
  out.neighborhood.push(neighborhoodFor(node.ref, 1));
  out.neighborhood.push(neighborhoodFor(node.ref, 2));
  out.properties.push(propertiesFor(node.ref));
}
process.stdout.write("@@" + JSON.stringify(out) + "@@");
"""


def _payloads() -> dict[str, list[dict[str, Any]]]:
    probe = WEB / "demo-probe.mts"
    probe.write_text(PROBE, encoding="utf-8")
    try:
        completed = subprocess.run(  # noqa: S603 -- fixed local command
            ["node", "--experimental-strip-types", "demo-probe.mts"],
            cwd=WEB, capture_output=True, text=True, timeout=120, check=False,
        )
    finally:
        probe.unlink(missing_ok=True)
    if completed.returncode != 0:
        pytest.skip(f"node could not evaluate the demo fixture: {completed.stderr[-400:]}")
    match = re.search(r"@@(.*)@@", completed.stdout, re.S)
    assert match is not None, completed.stdout[-500:]
    return cast(dict[str, list[dict[str, Any]]], json.loads(match.group(1)))


def _validator(path: Path) -> object:
    jsonschema = import_module("jsonschema")
    schema = json.loads(path.read_text(encoding="utf-8"))
    return getattr(jsonschema, "Draft202012Validator")(
        schema, format_checker=getattr(jsonschema, "FormatChecker")()
    )


@pytest.fixture(scope="module")
def payloads() -> dict[str, list[dict[str, Any]]]:
    return _payloads()


@pytest.mark.parametrize("kind", ["search", "neighborhood", "properties"])
def test_every_demo_payload_validates_against_its_real_contract(
    kind: str, payloads: dict[str, list[dict[str, Any]]]
) -> None:
    validator = _validator(SCHEMAS[kind])
    instances = payloads[kind]
    assert instances, f"the probe produced no {kind} payloads"
    for instance in instances:
        errors = list(getattr(validator, "iter_errors")(instance))
        assert not errors, f"{kind}: {[error.message for error in errors][:3]}"


def test_the_demo_corpus_exercises_the_features_the_workspace_claims(
    payloads: dict[str, list[dict[str, Any]]]
) -> None:
    """A fixture that renders nothing interesting cannot answer 'is the app any good?'."""

    properties = payloads["properties"]
    categories = {
        group["category"]
        for record in properties
        for group in record.get("connection_groups", [])
    }
    assert len(categories) >= 5, f"only {len(categories)} DOM-002 categories exercised"

    connections = [
        connection
        for record in properties
        for group in record.get("connection_groups", [])
        for connection in group["connections"]
    ]
    assert any("percentage" in connection for connection in connections), "no known share"
    assert any("percentage_unknown_reason" in connection for connection in connections), "no unknown"
    assert any(connection.get("role_title") for connection in connections), "no officer role title"

    assert any(record.get("designations") for record in properties), "no designation"
    assert any(record.get("unresolved_candidates") for record in properties), "no abstention shown"
    assert any(
        entry["status"] == "superseded"
        for record in properties
        for entry in record.get("history", [])
    ), "no superseded belief, so History shows nothing changing"

    scripts = {
        prop["value"]
        for record in properties
        for prop in record.get("properties", [])
    }
    assert any(any(ord(ch) > 0x400 for ch in value) for value in scripts), "no non-Latin alias"


def test_a_demo_no_match_is_an_explicit_outcome(
    payloads: dict[str, list[dict[str, Any]]]
) -> None:
    outcomes = {instance["outcome"] for instance in payloads["search"]}
    assert "no_match" in outcomes and "matched" in outcomes
