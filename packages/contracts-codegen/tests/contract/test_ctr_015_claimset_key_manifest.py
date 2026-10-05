"""Trusted ClaimSet verification-key manifest contract for CTR-015.

Primary-Spec: CTR-015

The Committer's trust roots are immutable RunConfig inputs.  Public-key rotation,
retirement, and revocation therefore create a new configuration identity; private
signing material never crosses this boundary.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Sequence
from copy import deepcopy
from datetime import datetime
from typing import cast

from hypothesis import given, settings
from hypothesis import strategies as st
from test_ctr_015_run_config import (
    CLAIMSET_KEY_ORDERING,
    CROSS_FIELD_DECLARATION,
    HASH_DECLARATION,
    ErrorFingerprint,
    JsonObject,
    PathPart,
    _array,
    _expected_config_hash,
    _format_errors,
    _load_schema,
    _object,
    _schema_errors,
    _valid_claimset_key_manifest,
    _valid_config,
)
from test_ctr_015_run_config import (
    _contract_errors as _base_contract_errors,
)

MANIFEST_FIELD = "claimset_key_manifest"
MANIFEST_VERSION = "1.0.0"
PUBLIC_KEY_PATTERN = "^[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$"
DOM_003_TIMESTAMP_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
KEY_FIELDS = frozenset({"key_id", "public_key", "valid_from", "valid_to", "state"})
KEY_STATES = frozenset({"active", "retired", "revoked"})
KEY_VALIDITY_ORDER: JsonObject = {
    "operation": "date_time_after",
    "left": "valid_to",
    "right": "valid_from",
    "when": "both_non_null",
}
RETIRED_REQUIRES_VALID_TO: JsonObject = {
    "if": {
        "properties": {"state": {"const": "retired"}},
        "required": ["state"],
    },
    "then": {
        "properties": {"valid_to": {"type": "string"}},
        "required": ["valid_to"],
    },
}


def _resolve_local_reference(schema: JsonObject, node: JsonObject) -> JsonObject:
    current = node
    seen: set[str] = set()
    while "$ref" in current:
        reference = current.get("$ref")
        assert isinstance(reference, str) and reference.startswith("#/"), (
            "the embedded ClaimSet key manifest must resolve offline"
        )
        assert reference not in seen, f"cyclic local schema reference: {reference}"
        seen.add(reference)
        resolved: object = schema
        for encoded_part in reference[2:].split("/"):
            part = encoded_part.replace("~1", "/").replace("~0", "~")
            resolved = _object(resolved, reference).get(part)
        current = _object(resolved, reference)
    return current


def _manifest_schema() -> JsonObject:
    schema = _load_schema()
    definitions = _object(schema.get("$defs"), "$defs")
    orchestration = _resolve_local_reference(
        schema,
        _object(definitions.get("orchestration"), "orchestration schema"),
    )
    properties = _object(orchestration.get("properties"), "orchestration properties")
    assert MANIFEST_FIELD in properties, (
        "CTR-015 requires the Committer public-key manifest inside the content-hashed "
        "orchestration configuration"
    )
    return _resolve_local_reference(
        schema,
        _object(properties[MANIFEST_FIELD], "claimset_key_manifest schema"),
    )


def _key_schema() -> JsonObject:
    schema = _load_schema()
    manifest = _manifest_schema()
    properties = _object(manifest.get("properties"), "claimset_key_manifest properties")
    keys_schema = _object(properties.get("keys"), "manifest keys schema")
    return _resolve_local_reference(
        schema,
        _object(keys_schema.get("items"), "manifest key item schema"),
    )


def _manifest_config() -> JsonObject:
    config = _valid_config()
    orchestration = _object(config["orchestration"], "orchestration")
    orchestration[MANIFEST_FIELD] = _valid_claimset_key_manifest()
    config["config_hash"] = _expected_config_hash(config)
    return config


def _manifest(document: JsonObject) -> JsonObject:
    orchestration = _object(document.get("orchestration"), "orchestration")
    return _object(orchestration.get(MANIFEST_FIELD), MANIFEST_FIELD)


def _keys(document: JsonObject) -> list[JsonObject]:
    raw_keys = _array(_manifest(document).get("keys"), "claimset manifest keys")
    for key in raw_keys:
        _object(key, "claimset manifest key")
    return cast(list[JsonObject], raw_keys)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or re.fullmatch(DOM_003_TIMESTAMP_PATTERN, value) is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _manifest_runtime_errors(document: JsonObject) -> set[ErrorFingerprint]:
    errors: set[ErrorFingerprint] = set()
    try:
        keys = _keys(document)
    except (AssertionError, KeyError, TypeError):
        return errors
    for index, key in enumerate(keys):
        raw_valid_from = key.get("valid_from")
        raw_valid_to = key.get("valid_to")
        valid_from = _timestamp(raw_valid_from)
        valid_to = _timestamp(raw_valid_to)
        if valid_from is None:
            errors.add(
                (
                    ("orchestration", MANIFEST_FIELD, "keys", str(index), "valid_from"),
                    CROSS_FIELD_DECLARATION,
                    "valid_from must be an explicit DOM-003 timestamp",
                )
            )
        if raw_valid_to is not None and valid_to is None:
            errors.add(
                (
                    ("orchestration", MANIFEST_FIELD, "keys", str(index), "valid_to"),
                    CROSS_FIELD_DECLARATION,
                    "non-null valid_to must be an explicit DOM-003 timestamp",
                )
            )
        if valid_from is not None and valid_to is not None and valid_to <= valid_from:
            errors.add(
                (
                    ("orchestration", MANIFEST_FIELD, "keys", str(index), "valid_to"),
                    CROSS_FIELD_DECLARATION,
                    "valid_to must be strictly later than valid_from",
                )
            )
        if key.get("state") == "retired" and key.get("valid_to") is None:
            errors.add(
                (
                    ("orchestration", MANIFEST_FIELD, "keys", str(index), "valid_to"),
                    CROSS_FIELD_DECLARATION,
                    "retired keys require a closed validity interval",
                )
            )
    return errors


def _contract_errors(document: JsonObject) -> set[ErrorFingerprint]:
    return _base_contract_errors(document) | _manifest_runtime_errors(document)


def _assert_accepted(document: JsonObject) -> None:
    errors = _contract_errors(document)
    assert not errors, "CTR-015 rejected a valid key manifest:\n" + _format_errors(errors)


def _assert_new_contract_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart],
) -> None:
    baseline = _contract_errors(valid)
    assert not baseline, "valid key manifest has contract errors:\n" + _format_errors(baseline)
    new_errors = _contract_errors(invalid) - baseline
    assert new_errors, "invalid key manifest introduced no contract error"
    normalized = tuple(str(part) for part in expected_path)
    assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
        f"expected an error at {normalized!r}; got:\n{_format_errors(new_errors)}"
    )


def _assert_new_schema_error(
    valid: JsonObject,
    invalid: JsonObject,
    expected_path: Sequence[PathPart],
) -> None:
    baseline = _schema_errors(valid)
    assert not baseline, "valid key manifest has schema errors:\n" + _format_errors(baseline)
    new_errors = _schema_errors(invalid) - baseline
    assert new_errors, "invalid key manifest introduced no JSON Schema error"
    normalized = tuple(str(part) for part in expected_path)
    assert any(path[: len(normalized)] == normalized for path, _, _ in new_errors), (
        f"expected a schema error at {normalized!r}; got:\n{_format_errors(new_errors)}"
    )


def _canonical_public_key(raw_key: bytes) -> str:
    return base64.urlsafe_b64encode(raw_key).rstrip(b"=").decode("ascii")


def _refresh_hash(document: JsonObject) -> None:
    document["config_hash"] = _expected_config_hash(document)


def test_ctr_015_claimset_key_manifest_is_required_closed_bounded_and_versioned() -> None:
    schema = _load_schema()
    definitions = _object(schema.get("$defs"), "$defs")
    orchestration = _resolve_local_reference(
        schema,
        _object(definitions.get("orchestration"), "orchestration schema"),
    )
    required = orchestration.get("required")
    assert isinstance(required, list) and MANIFEST_FIELD in required

    manifest = _manifest_schema()
    assert manifest.get("type") == "object"
    assert manifest.get("additionalProperties") is False
    manifest_required = manifest.get("required")
    manifest_properties = _object(manifest.get("properties"), "manifest properties")
    assert isinstance(manifest_required, list)
    assert set(manifest_required) == {"manifest_version", "keys"}
    assert set(manifest_properties) == {"manifest_version", "keys"}

    version = _object(manifest_properties["manifest_version"], "manifest manifest_version")
    assert version.get("type") == "string"
    assert version.get("const") == MANIFEST_VERSION

    keys_schema = _object(manifest_properties["keys"], "manifest keys")
    assert keys_schema.get("type") == "array"
    assert keys_schema.get("minItems") == 1
    maximum = keys_schema.get("maxItems")
    assert isinstance(maximum, int) and not isinstance(maximum, bool)
    assert 1 <= maximum <= 256
    _assert_accepted(_manifest_config())


def test_ctr_015_claimset_keys_are_closed_lifecycle_records() -> None:
    key_schema = _key_schema()
    assert key_schema.get("type") == "object"
    assert key_schema.get("additionalProperties") is False
    required = key_schema.get("required")
    properties = _object(key_schema.get("properties"), "key properties")
    assert isinstance(required, list)
    assert set(required) == KEY_FIELDS
    assert set(properties) == KEY_FIELDS

    key_id = _object(properties["key_id"], "key_id schema")
    assert key_id.get("type") == "string"
    assert key_id.get("minLength") == 1
    maximum = key_id.get("maxLength")
    assert isinstance(maximum, int) and 1 <= maximum <= 128
    assert key_id.get("pattern") == "\\S"

    public_key = _object(properties["public_key"], "public_key schema")
    assert public_key.get("type") == "string"
    assert public_key.get("minLength") == 43
    assert public_key.get("maxLength") == 43
    assert public_key.get("pattern") == PUBLIC_KEY_PATTERN

    valid_from = _object(properties["valid_from"], "valid_from schema")
    valid_to = _object(properties["valid_to"], "valid_to schema")
    assert valid_from.get("type") == "string"
    assert valid_from.get("format") == "date-time"
    assert valid_from.get("pattern") == DOM_003_TIMESTAMP_PATTERN
    assert set(cast(list[object], valid_to.get("type"))) == {"string", "null"}
    assert valid_to.get("format") == "date-time"
    assert valid_to.get("pattern") == DOM_003_TIMESTAMP_PATTERN

    state = _object(properties["state"], "state schema")
    assert set(cast(list[object], state.get("enum"))) == KEY_STATES
    constraints = key_schema.get(CROSS_FIELD_DECLARATION)
    assert isinstance(constraints, list) and KEY_VALIDITY_ORDER in constraints
    conditional_rules = key_schema.get("allOf")
    assert isinstance(conditional_rules, list)
    assert RETIRED_REQUIRES_VALID_TO in conditional_rules


def test_ctr_015_key_ids_are_unique_and_stably_ordered_for_hashing() -> None:
    declaration = _object(_load_schema().get(HASH_DECLARATION), HASH_DECLARATION)
    ordering = declaration.get("stable_ordering")
    assert isinstance(ordering, list) and CLAIMSET_KEY_ORDERING in ordering

    valid = _manifest_config()
    _assert_accepted(valid)

    reversed_keys = deepcopy(valid)
    _keys(reversed_keys).reverse()
    _refresh_hash(reversed_keys)
    _assert_new_contract_error(
        valid,
        reversed_keys,
        ("orchestration", MANIFEST_FIELD, "keys"),
    )

    duplicate_id = deepcopy(valid)
    duplicate = deepcopy(_keys(duplicate_id)[0])
    duplicate["public_key"] = _canonical_public_key(bytes([2]) * 32)
    _keys(duplicate_id).append(duplicate)
    _keys(duplicate_id).sort(key=lambda item: cast(str, item["key_id"]))
    _refresh_hash(duplicate_id)
    _assert_new_contract_error(
        valid,
        duplicate_id,
        ("orchestration", MANIFEST_FIELD, "keys"),
    )


@settings(max_examples=32, deadline=None)
@given(raw_key=st.binary(min_size=32, max_size=32))
def test_ctr_015_accepts_any_canonical_32_byte_ed25519_public_key(raw_key: bytes) -> None:
    public_key = _canonical_public_key(raw_key)
    assert len(public_key) == 43
    assert "=" not in public_key
    assert base64.urlsafe_b64decode(public_key + "=") == raw_key
    assert _canonical_public_key(base64.urlsafe_b64decode(public_key + "=")) == public_key

    config = _manifest_config()
    _keys(config)[1]["public_key"] = public_key
    _refresh_hash(config)
    _assert_accepted(config)


def test_ctr_015_rejects_noncanonical_or_wrong_size_ed25519_public_keys() -> None:
    valid = _manifest_config()
    _assert_accepted(valid)
    invalid_public_keys = (
        "",
        "A" * 42,
        "A" * 44,
        "A" * 43 + "=",
        "A" * 42 + "B",
        "+" + "A" * 42,
        "/" + "A" * 42,
        _canonical_public_key(bytes(31)),
        _canonical_public_key(bytes(33)),
    )
    for public_key in invalid_public_keys:
        invalid = deepcopy(valid)
        _keys(invalid)[1]["public_key"] = public_key
        _refresh_hash(invalid)
        _assert_new_contract_error(
            valid,
            invalid,
            ("orchestration", MANIFEST_FIELD, "keys", 1, "public_key"),
        )


def test_ctr_015_rejects_missing_empty_malformed_or_unbounded_manifests() -> None:
    valid = _manifest_config()
    _assert_accepted(valid)

    manifest_schema = _manifest_schema()
    keys_schema = _object(
        _object(manifest_schema.get("properties"), "manifest properties").get("keys"),
        "keys schema",
    )
    maximum = keys_schema.get("maxItems")
    assert isinstance(maximum, int) and not isinstance(maximum, bool)

    missing = deepcopy(valid)
    del _object(missing["orchestration"], "orchestration")[MANIFEST_FIELD]
    _refresh_hash(missing)

    empty = deepcopy(valid)
    _manifest(empty)["keys"] = []
    _refresh_hash(empty)

    malformed_version = deepcopy(valid)
    _manifest(malformed_version)["manifest_version"] = 1
    _refresh_hash(malformed_version)

    unknown_version = deepcopy(valid)
    _manifest(unknown_version)["manifest_version"] = "2.0.0"
    _refresh_hash(unknown_version)

    missing_key_field = deepcopy(valid)
    del _keys(missing_key_field)[0]["public_key"]
    _refresh_hash(missing_key_field)

    extra_manifest_field = deepcopy(valid)
    _manifest(extra_manifest_field)["fallback_key_id"] = "producer-signing-key-2026-09"
    _refresh_hash(extra_manifest_field)

    too_many = deepcopy(valid)
    generated_keys: list[JsonObject] = []
    for index in range(maximum + 1):
        generated_keys.append(
            {
                "key_id": f"producer-signing-key-{index:04d}",
                "public_key": _canonical_public_key(index.to_bytes(32, "big")),
                "valid_from": "2026-01-01T00:00:00Z",
                "valid_to": None,
                "state": "active",
            }
        )
    _manifest(too_many)["keys"] = generated_keys
    _refresh_hash(too_many)

    cases = (
        (missing, ("orchestration",)),
        (empty, ("orchestration", MANIFEST_FIELD, "keys")),
        (malformed_version, ("orchestration", MANIFEST_FIELD, "manifest_version")),
        (unknown_version, ("orchestration", MANIFEST_FIELD, "manifest_version")),
        (missing_key_field, ("orchestration", MANIFEST_FIELD, "keys", 0)),
        (extra_manifest_field, ("orchestration", MANIFEST_FIELD)),
        (too_many, ("orchestration", MANIFEST_FIELD, "keys")),
    )
    for invalid, expected_path in cases:
        _assert_new_contract_error(valid, invalid, expected_path)


def test_ctr_015_rejects_private_signing_material_at_every_key_record() -> None:
    valid = _manifest_config()
    _assert_accepted(valid)
    for field in ("private_key", "private_key_seed", "secret_key"):
        invalid = deepcopy(valid)
        _keys(invalid)[0][field] = _canonical_public_key(bytes([7]) * 32)
        _refresh_hash(invalid)
        _assert_new_contract_error(
            valid,
            invalid,
            ("orchestration", MANIFEST_FIELD, "keys", 0),
        )


def test_ctr_015_enforces_dom_003_key_validity_intervals() -> None:
    key_schema = _key_schema()
    constraints = key_schema.get(CROSS_FIELD_DECLARATION)
    assert isinstance(constraints, list) and KEY_VALIDITY_ORDER in constraints

    valid = _manifest_config()
    _assert_accepted(valid)

    offset_interval = deepcopy(valid)
    key = _keys(offset_interval)[1]
    key["valid_from"] = "2026-09-08T10:15:30.123+02:00"
    key["valid_to"] = "2026-10-08T10:15:30.123+02:00"
    _refresh_hash(offset_interval)
    _assert_accepted(offset_interval)

    malformed_start = deepcopy(valid)
    _keys(malformed_start)[1]["valid_from"] = "2026-09-08"
    _refresh_hash(malformed_start)

    missing_zone = deepcopy(valid)
    _keys(missing_zone)[1]["valid_from"] = "2026-09-08T10:15:30"
    _refresh_hash(missing_zone)

    malformed_end = deepcopy(valid)
    _keys(malformed_end)[1]["valid_to"] = "2026-10-08"
    _refresh_hash(malformed_end)

    missing_end_zone = deepcopy(valid)
    _keys(missing_end_zone)[1]["valid_to"] = "2026-10-08T10:15:30"
    _refresh_hash(missing_end_zone)

    retired_without_end = deepcopy(valid)
    _keys(retired_without_end)[0]["valid_to"] = None
    _refresh_hash(retired_without_end)

    reversed_interval = deepcopy(valid)
    reversed_key = _keys(reversed_interval)[1]
    reversed_key["valid_from"] = "2026-10-01T00:00:00Z"
    reversed_key["valid_to"] = "2026-09-30T23:59:59Z"
    _refresh_hash(reversed_interval)

    empty_interval = deepcopy(valid)
    empty_key = _keys(empty_interval)[1]
    empty_key["valid_from"] = "2026-10-01T00:00:00Z"
    empty_key["valid_to"] = "2026-10-01T00:00:00Z"
    _refresh_hash(empty_interval)

    for invalid in (
        malformed_start,
        missing_zone,
        malformed_end,
        missing_end_zone,
        reversed_interval,
        empty_interval,
    ):
        _assert_new_contract_error(
            valid,
            invalid,
            ("orchestration", MANIFEST_FIELD, "keys", 1),
        )
    _assert_new_schema_error(
        valid,
        retired_without_end,
        ("orchestration", MANIFEST_FIELD, "keys", 0, "valid_to"),
    )


def test_ctr_015_accepts_only_active_retired_or_revoked_key_state() -> None:
    valid = _manifest_config()
    _assert_accepted(valid)
    for invalid_state in ("ACTIVE", "expired", "compromised", "", None):
        invalid = deepcopy(valid)
        _keys(invalid)[1]["state"] = invalid_state
        _refresh_hash(invalid)
        _assert_new_contract_error(
            valid,
            invalid,
            ("orchestration", MANIFEST_FIELD, "keys", 1, "state"),
        )


def test_ctr_015_trust_and_lifecycle_changes_create_new_configuration_identity() -> None:
    valid = _manifest_config()
    _assert_accepted(valid)

    changes: tuple[Callable[[JsonObject], None], ...] = (
        lambda document: _keys(document)[1].__setitem__("key_id", "producer-signing-key-2026-10"),
        lambda document: _keys(document)[1].__setitem__(
            "public_key", _canonical_public_key(bytes([2]) * 32)
        ),
        lambda document: _keys(document)[1].__setitem__("valid_from", "2026-09-02T00:00:00Z"),
        lambda document: _keys(document)[0].__setitem__("valid_to", "2026-09-29T23:59:59Z"),
        lambda document: _keys(document)[1].__setitem__("state", "revoked"),
        lambda document: _keys(document).append(
            {
                "key_id": "producer-signing-key-2026-10",
                "public_key": _canonical_public_key(bytes([3]) * 32),
                "valid_from": "2026-10-01T00:00:00Z",
                "valid_to": None,
                "state": "active",
            }
        ),
        lambda document: _keys(document).__delitem__(0),
    )

    for change in changes:
        changed = deepcopy(valid)
        change(changed)
        changed_hash = _expected_config_hash(changed)
        assert changed_hash != valid["config_hash"]

        stale_hash = deepcopy(changed)
        stale_hash["config_hash"] = valid["config_hash"]
        _assert_new_contract_error(valid, stale_hash, ("config_hash",))

        changed["config_hash"] = changed_hash
        _assert_accepted(changed)
