"""CTR-009/BEH-032: undated replay refusal survives every contract binding."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast

JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/evidence_pack.schema.json"
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
GENERATOR_PATH = PACKAGE_ROOT / "src/nodetrust_contracts_codegen/generate.py"
PYTHON_ARTIFACT = PACKAGE_ROOT / "generated/python/nodetrust_contracts/__init__.py"
TYPESCRIPT_ARTIFACT = PACKAGE_ROOT / "generated/typescript/index.ts"

REJECTED_LEAD_REASONS = frozenset(
    {
        "duplicate",
        "irrelevant",
        "paywalled",
        "published_after_as_of",
        "rate_limited",
        "robots_disallowed",
        "undated_replay",
    }
)
UNKNOWN_REASON = "unclassified_replay_refusal"


class _ValidationError(Protocol):
    absolute_path: Iterable[object]


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationError]: ...


jsonschema_module = import_module("jsonschema")
draft_validator_class = getattr(jsonschema_module, "Draft202012Validator")
check_schema = cast(Callable[[object], None], getattr(draft_validator_class, "check_schema"))
validator_factory = cast(Callable[[object], object], draft_validator_class)


def _schema() -> JsonObject:
    value: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _reason_schema(schema: JsonObject) -> JsonObject:
    properties = schema.get("properties")
    assert isinstance(properties, dict)
    rejected = properties.get("leads_rejected")
    assert isinstance(rejected, dict)
    items = rejected.get("items")
    assert isinstance(items, dict)
    item_properties = items.get("properties")
    assert isinstance(item_properties, dict)
    reason = item_properties.get("reason")
    assert isinstance(reason, dict)
    return cast(JsonObject, reason)


def _evidence_pack(reason: str) -> JsonObject:
    return {
        "task_id": "10000000-0000-4000-8000-000000000001",
        "adapter": "cli-harness",
        "document_version_ids": [],
        "leads_rejected": [
            {
                "url": "https://example.invalid/undated-record",
                "reason": reason,
            }
        ],
        "coverage": {
            "sources_checked": [],
            "sources_failed": ["example.invalid"],
            "open_questions": ["Publication time is unavailable."],
        },
        "budget_report": {},
        "trace_id": "trace-undated-replay",
    }


def _validation_errors(schema: JsonObject, instance: object) -> tuple[_ValidationError, ...]:
    check_schema(schema)
    validator = cast(_SchemaValidator, validator_factory(schema))
    return tuple(validator.iter_errors(instance))


def _python_reason_roster() -> frozenset[str]:
    tree = ast.parse(PYTHON_ARTIFACT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "EvidencePackLeadsRejectedItems":
            for statement in node.body:
                if (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                    and statement.target.id == "reason"
                ):
                    return frozenset(
                        child.value
                        for child in ast.walk(statement.annotation)
                        if isinstance(child, ast.Constant) and isinstance(child.value, str)
                    )
    raise AssertionError("generated Python binding lacks the rejected-lead reason field")


def _typescript_reason_roster() -> frozenset[str]:
    source = TYPESCRIPT_ARTIFACT.read_text(encoding="utf-8")
    interface = re.search(
        r"export interface EvidencePackLeadsRejectedItems \{(?P<body>.*?)\n\}",
        source,
        flags=re.DOTALL,
    )
    assert interface is not None, "generated TypeScript rejected-lead binding is missing"
    reason = re.search(r"readonly reason\?: (?P<values>[^;]+);", interface.group("body"))
    assert reason is not None, "generated TypeScript rejected-lead reason field is missing"
    return frozenset(re.findall(r'"([^"]+)"', reason.group("values")))


def test_ctr_009_closes_undated_replay_reason_across_schema_and_bindings() -> None:
    schema = _schema()
    assert schema.get("additionalProperties") is False

    reason_schema = _reason_schema(schema)
    enum = reason_schema.get("enum")
    assert isinstance(enum, list)
    assert frozenset(enum) == REJECTED_LEAD_REASONS

    assert not _validation_errors(schema, _evidence_pack("undated_replay"))
    unknown_errors = _validation_errors(schema, _evidence_pack(UNKNOWN_REASON))
    assert unknown_errors
    assert any(
        tuple(error.absolute_path) == ("leads_rejected", 0, "reason") for error in unknown_errors
    )

    assert _python_reason_roster() == REJECTED_LEAD_REASONS
    assert _typescript_reason_roster() == REJECTED_LEAD_REASONS


def test_ctr_009_generated_bindings_remain_current() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(GENERATOR_PATH),
            "--schema-dir",
            str(SCHEMA_PATH.parent),
            "--python-out",
            str(PYTHON_ARTIFACT),
            "--typescript-out",
            str(TYPESCRIPT_ARTIFACT),
            "--check",
        ],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (
        "CTR-009 generated bindings drifted from the schema source. Regenerate both "
        f"artifacts.\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
