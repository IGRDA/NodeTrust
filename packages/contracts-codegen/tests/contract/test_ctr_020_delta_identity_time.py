"""CTR-020 correction tests for DELTA transition identity and world time."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, datetime
from importlib import import_module
from pathlib import Path
from typing import Any, Protocol, cast, get_args

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "query_delta.schema.json"

JsonObject = dict[str, Any]


class _GeneratedField(Protocol):
    annotation: object
    default_factory: object

    def is_required(self) -> bool: ...


class _GeneratedChangeModel(Protocol):
    model_fields: Mapping[str, _GeneratedField]


def _schema() -> JsonObject:
    value: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(JsonObject, value)


def _change_contract(schema: JsonObject) -> JsonObject:
    definitions = cast(JsonObject, schema["$defs"])
    return cast(JsonObject, definitions["changeBase"])


def _generated_change_model() -> _GeneratedChangeModel:
    generated = import_module("nodetrust_contracts")
    model = getattr(generated, "QueryDeltaChangeBase", None)
    assert isinstance(model, type), "CTR-020 generated Python change type is missing"
    return cast(_GeneratedChangeModel, model)


def test_effective_at_is_a_world_date_not_an_api_invented_midnight_instant() -> None:
    schema = _schema()
    definitions = cast(JsonObject, schema["$defs"])
    change = _change_contract(schema)
    properties = cast(JsonObject, change["properties"])
    effective_at = cast(JsonObject, properties["effective_at"])
    alternatives = cast(list[JsonObject], effective_at["oneOf"])

    assert {"$ref": "#/$defs/instant"} not in alternatives, (
        "effective_at is DOM-003 world time; an API RFC3339 instant invites invented midnight UTC"
    )
    assert {"type": "null"} in alternatives
    known_time = next(option for option in alternatives if option != {"type": "null"})
    reference = known_time.get("$ref")
    if isinstance(reference, str):
        prefix = "#/$defs/"
        assert reference.startswith(prefix)
        world_date = cast(JsonObject, definitions[reference.removeprefix(prefix)])
    else:
        world_date = known_time
    assert world_date["type"] == "string"
    assert world_date["format"] == "date"

    jsonschema = import_module("jsonschema")
    validator = jsonschema.Draft202012Validator(
        world_date,
        format_checker=jsonschema.FormatChecker(),
    )
    assert list(validator.iter_errors("2026-07-03")) == []
    assert list(validator.iter_errors("2026-07-03T00:00:00Z"))

    field = _generated_change_model().model_fields["effective_at"]
    annotation_members = set(get_args(field.annotation))
    assert date in annotation_members
    assert datetime not in annotation_members
    assert type(None) in annotation_members


def test_change_id_is_required_retained_transition_identity_not_serializer_output() -> None:
    change = _change_contract(_schema())
    required = cast(list[str], change["required"])
    properties = cast(JsonObject, change["properties"])
    change_id = cast(JsonObject, properties["change_id"])

    assert "change_id" in required
    description = change_id.get("description")
    assert isinstance(description, str), (
        "change_id must document its retained accepted-transition identity"
    )
    normalized = description.casefold().replace("-", " ")
    assert all(
        concept in normalized
        for concept in ("stable", "retained", "accepted transition", "serializ")
    )
    assert "never" in normalized or "not " in normalized

    field = _generated_change_model().model_fields["change_id"]
    assert field.is_required()
    assert field.default_factory is None
