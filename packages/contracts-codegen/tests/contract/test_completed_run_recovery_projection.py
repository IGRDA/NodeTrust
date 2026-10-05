"""Cross-contract completion and recovery provenance gates for T273.

CTR-024 may call a run completed only from a verified CTR-026 recovery
checkpoint.  CTR-034 then cites that completed run.  These tests make the
projection between the three closed contracts executable: no serializer may
invent a completion proof, a manifest identity, a final-envelope digest, or a
WorldClock value while joining them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Final, cast

import pytest

JsonObject = dict[str, Any]

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
_RUN_ENVELOPE_PATH = _REPOSITORY_ROOT / "contracts/schema/run_envelope.schema.json"
_RECOVERY_CHECKPOINT_PATH = _REPOSITORY_ROOT / "contracts/schema/recovery_checkpoint.schema.json"
_CITATION_CHAIN_PATH = _REPOSITORY_ROOT / "contracts/schema/citation_chain.schema.json"


class _Sentinel(Enum):
    NOT_SPECIFIED = "not-specified"


_NOT_SPECIFIED: Final = _Sentinel.NOT_SPECIFIED


@dataclass(frozen=True)
class _Source:
    path: str
    const: object = _NOT_SPECIFIED
    compatible_with_target: bool = False


@dataclass(frozen=True)
class _Projection:
    target: str
    sources: tuple[_Source, ...]
    target_const: object = _NOT_SPECIFIED
    runtime_constraints: tuple[JsonObject, ...] = ()


_PHYSICAL_STORE_INEQUALITY: JsonObject = {
    "operation": "physical_store_not_equal",
    "left": "failure_domain.primary_store.physical_store_id",
    "right": "failure_domain.recovery_store.physical_store_id",
    "identity_basis": "physical_store",
}
_READ_BACK_INTEGRITY: JsonObject = {
    "operation": "read_back_digest_and_size_equal",
    "archive": "archive",
    "artifact_root": "artifact_root",
    "proof": "copy_verification",
}
_ATOMIC_MANIFEST_PUBLICATION: JsonObject = {
    "operation": "manifest_published_last_atomically",
    "publication": "publication",
    "method": "atomic_rename",
    "directory_sync_required": True,
}
_HIGH_WATER_DURABILITY: JsonObject = {
    "operation": "equal",
    "left": "archive.included_outbox_high_water_mark",
    "right": "outbox_high_water_mark",
}

# Each CTR-024 completion field has one deterministic CTR-026 proof recipe.
# A direct value is copied only when its schema is compatible.  Boolean and
# literal results are projected only from required, closed proof fields whose
# value is fixed by the accepted recovery contract.
_COMPLETION_PROJECTIONS = (
    _Projection(
        "checkpoint_id",
        (_Source("checkpoint_id", compatible_with_target=True),),
    ),
    _Projection(
        "recovery_manifest_artifact_id",
        (_Source("recovery_manifest_artifact_id", compatible_with_target=True),),
    ),
    _Projection(
        "verified_at",
        (_Source("verification.verified_at", compatible_with_target=True),),
    ),
    _Projection(
        "failure_domain",
        (
            _Source("failure_domain.primary_store.medium_kind", "internal_disk"),
            _Source(
                "failure_domain.recovery_store.medium_kind",
                "external_local_medium",
            ),
            _Source("failure_domain.recovery_store.encryption.status", "verified"),
            _Source("failure_domain.preflight.physical_store_identity_verified", True),
            _Source("failure_domain.preflight.encryption_verified", True),
        ),
        target_const="physically_distinct_encrypted_local_medium",
        runtime_constraints=(_PHYSICAL_STORE_INEQUALITY,),
    ),
    _Projection(
        "transaction_high_water_durable",
        (
            _Source("restore_verification.outbox_position_verified", True),
            _Source("archive.included_outbox_high_water_mark"),
            _Source("outbox_high_water_mark"),
        ),
        target_const=True,
        runtime_constraints=(_HIGH_WATER_DURABILITY,),
    ),
    _Projection(
        "artifact_digests_verified",
        (_Source("verification.artifact_manifest_verified", True),),
        target_const=True,
        runtime_constraints=(_READ_BACK_INTEGRITY,),
    ),
    _Projection(
        "postgres_archive_verified",
        (_Source("verification.archive_verified", True),),
        target_const=True,
        runtime_constraints=(_READ_BACK_INTEGRITY,),
    ),
    _Projection(
        "closed_manifest_verified",
        (
            _Source("publication.status", "published"),
            _Source("publication.manifest_closed_at"),
            _Source("verification.artifact_manifest_verified", True),
        ),
        target_const=True,
        runtime_constraints=(_ATOMIC_MANIFEST_PUBLICATION,),
    ),
    _Projection(
        "encryption_verified",
        (_Source("failure_domain.preflight.encryption_verified", True),),
        target_const=True,
    ),
    _Projection(
        "distinct_medium_verified",
        (
            _Source("failure_domain.preflight.physical_store_identity_verified", True),
            _Source("verification.second_medium_verified", True),
        ),
        target_const=True,
        runtime_constraints=(_PHYSICAL_STORE_INEQUALITY,),
    ),
    _Projection(
        "second_medium_read_back_verified",
        (_Source("verification.read_back_verified", True),),
        target_const=True,
        runtime_constraints=(_READ_BACK_INTEGRITY,),
    ),
    _Projection(
        "manifest_published_last",
        (_Source("publication.manifest_published_last", True),),
        target_const=True,
        runtime_constraints=(_ATOMIC_MANIFEST_PUBLICATION,),
    ),
    _Projection(
        "directory_synced",
        (_Source("publication.manifest_directory_synced_at"),),
        target_const=True,
        runtime_constraints=(_ATOMIC_MANIFEST_PUBLICATION,),
    ),
)

_FINAL_ENVELOPE_DIGEST_DERIVATION: JsonObject = {
    "operation": "canonical_json_sha256",
    "source": "$",
    "when": "state.state=completed",
    "canonicalization": "RFC8785",
    "digest_algorithm": "sha256",
    "output_encoding": "sha256:<lowercase-hex>",
    "target_contract": "CTR-034",
    "target": "run.run_envelope_digest",
}


def _load_schema(path: Path) -> JsonObject:
    decoded: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), f"{path.name} must contain a JSON object"
    return cast(JsonObject, decoded)


def _as_object(value: object, *, context: str) -> JsonObject:
    assert isinstance(value, dict), f"{context} must be an object"
    return cast(JsonObject, value)


def _dereference(schema: JsonObject, node: JsonObject) -> JsonObject:
    seen: set[str] = set()
    current = node
    while isinstance(current.get("$ref"), str):
        reference = cast(str, current["$ref"])
        assert reference.startswith("#/$defs/"), (
            f"only local contract references are projectable, got {reference!r}"
        )
        assert reference not in seen, f"circular local schema reference: {reference}"
        seen.add(reference)
        definition_name = reference.removeprefix("#/$defs/")
        definitions = _as_object(schema.get("$defs"), context="$defs")
        current = _as_object(
            definitions.get(definition_name),
            context=f"definition {definition_name!r}",
        )
    return current


def _required_node(schema: JsonObject, start: JsonObject, path: str) -> JsonObject:
    current = start
    walked: list[str] = []
    for segment in path.split("."):
        current = _dereference(schema, current)
        context = ".".join(walked) or "schema root"
        properties = _as_object(current.get("properties"), context=f"{context}.properties")
        required = current.get("required")
        assert isinstance(required, list), f"{context} must declare required fields"
        assert segment in required, f"{path!r} is not retained: {segment!r} is optional"
        assert segment in properties, f"{path!r} has no schema for {segment!r}"
        current = _as_object(properties[segment], context=f"property {path!r}")
        walked.append(segment)
    return _dereference(schema, current)


def _definition(schema: JsonObject, name: str) -> JsonObject:
    definitions = _as_object(schema.get("$defs"), context="$defs")
    return _dereference(
        schema,
        _as_object(definitions.get(name), context=f"definition {name!r}"),
    )


def _assert_compatible_source(target: JsonObject, source: JsonObject, *, path: str) -> None:
    for keyword in ("type", "format", "pattern"):
        target_value = target.get(keyword)
        if target_value is not None:
            assert source.get(keyword) == target_value, (
                f"CTR-026 {path!r} cannot supply CTR-024 completion value: "
                f"{keyword} is {source.get(keyword)!r}, expected {target_value!r}"
            )
    if "const" in target:
        assert source.get("const") == target["const"], (
            f"CTR-026 {path!r} does not retain required literal {target['const']!r}"
        )


def _runtime_constraints(schema: JsonObject) -> list[JsonObject]:
    raw_constraints = schema.get("x-nodetrust-runtime-constraints")
    assert isinstance(raw_constraints, list), (
        "CTR-026/CTR-024 must declare non-JSON-Schema derivations as runtime constraints"
    )
    return [
        _as_object(item, context="x-nodetrust-runtime-constraints item") for item in raw_constraints
    ]


def _assert_runtime_constraint(schema: JsonObject, expected: JsonObject) -> JsonObject:
    constraints = _runtime_constraints(schema)
    matching = next(
        (
            candidate
            for candidate in constraints
            if all(candidate.get(key) == value for key, value in expected.items())
        ),
        None,
    )
    assert matching is not None, "missing deterministic contract operation: " + json.dumps(
        expected, sort_keys=True
    )
    return matching


def test_completion_projection_enumerates_every_ctr_024_field() -> None:
    run_envelope = _load_schema(_RUN_ENVELOPE_PATH)
    verification = _definition(run_envelope, "checkpointVerification")
    required = verification.get("required")
    assert isinstance(required, list)

    mapped = [projection.target for projection in _COMPLETION_PROJECTIONS]
    assert len(mapped) == len(set(mapped)), "completion projection repeats a target field"
    assert set(mapped) == set(required), (
        "the recovery projection must explicitly account for every required "
        f"checkpoint-verification field; mapped={sorted(mapped)!r}, "
        f"required={sorted(required)!r}"
    )


@pytest.mark.parametrize(
    "projection",
    _COMPLETION_PROJECTIONS,
    ids=[projection.target for projection in _COMPLETION_PROJECTIONS],
)
def test_completed_field_is_retained_or_mechanically_derived(
    projection: _Projection,
) -> None:
    run_envelope = _load_schema(_RUN_ENVELOPE_PATH)
    recovery = _load_schema(_RECOVERY_CHECKPOINT_PATH)
    verification = _definition(run_envelope, "checkpointVerification")
    target = _required_node(run_envelope, verification, projection.target)

    if projection.target_const is not _NOT_SPECIFIED:
        assert target.get("const") == projection.target_const

    for source in projection.sources:
        source_node = _required_node(recovery, recovery, source.path)
        if source.const is not _NOT_SPECIFIED:
            assert source_node.get("const") == source.const, (
                f"CTR-026 {source.path!r} cannot prove {projection.target!r}: "
                f"expected const {source.const!r}, got {source_node.get('const')!r}"
            )
        if source.compatible_with_target:
            _assert_compatible_source(target, source_node, path=source.path)

    for expected_constraint in projection.runtime_constraints:
        _assert_runtime_constraint(recovery, expected_constraint)


def test_completed_run_digest_has_an_acyclic_canonical_derivation() -> None:
    run_envelope = _load_schema(_RUN_ENVELOPE_PATH)
    citation_chain = _load_schema(_CITATION_CHAIN_PATH)
    citation_run = _definition(citation_chain, "run")
    citation_digest = _required_node(
        citation_chain,
        citation_run,
        "run_envelope_digest",
    )
    assert citation_digest.get("pattern") == r"^sha256:[0-9a-f]{64}$"

    derivation = _assert_runtime_constraint(run_envelope, _FINAL_ENVELOPE_DIGEST_DERIVATION)
    assert _FINAL_ENVELOPE_DIGEST_DERIVATION["source"] == "$"
    assert (
        _FINAL_ENVELOPE_DIGEST_DERIVATION["target"] != _FINAL_ENVELOPE_DIGEST_DERIVATION["source"]
    ), "the final envelope digest must not include itself as an input"

    properties = _as_object(run_envelope.get("properties"), context="CTR-024 properties")
    retained_digest_paths = {f"/{name}" for name in properties if "envelope_digest" in name}
    excluded_paths = derivation.get("excluded_paths", [])
    assert isinstance(excluded_paths, list), "digest excluded_paths must be an array"
    assert retained_digest_paths <= set(excluded_paths), (
        "a digest retained inside the RunEnvelope must be excluded from its own "
        f"canonical input; missing exclusions="
        f"{sorted(retained_digest_paths - set(excluded_paths))!r}"
    )


def test_citation_world_clock_is_retained_by_its_completed_run_checkpoint() -> None:
    run_envelope = _load_schema(_RUN_ENVELOPE_PATH)
    recovery = _load_schema(_RECOVERY_CHECKPOINT_PATH)
    citation_chain = _load_schema(_CITATION_CHAIN_PATH)
    citation_run = _definition(citation_chain, "run")
    citation_clock = _required_node(citation_chain, citation_run, "world_clock_as_of")

    run_id = _required_node(run_envelope, run_envelope, "run_id")
    recovery_run_id = _required_node(recovery, recovery, "run_id")
    citation_run_id = _required_node(citation_chain, citation_run, "run_id")
    _assert_compatible_source(run_id, recovery_run_id, path="CTR-026 run_id")
    _assert_compatible_source(run_id, citation_run_id, path="CTR-034 run.run_id")

    candidates: list[tuple[str, JsonObject]] = []
    for label, schema, path in (
        ("CTR-024 world_clock_as_of", run_envelope, "world_clock_as_of"),
        ("CTR-024 world_clock.as_of", run_envelope, "world_clock.as_of"),
        ("CTR-026 world_clock.as_of", recovery, "world_clock.as_of"),
    ):
        try:
            candidate = _required_node(schema, schema, path)
        except AssertionError:
            continue
        candidates.append((label, candidate))

    assert candidates, (
        "CTR-034 run.world_clock_as_of has no retained source in the completed "
        "CTR-024 run or its CTR-026 checkpoint; DOM-003 forbids substituting "
        "created_at, started_at, recorded_at, or another clock"
    )
    for label, candidate in candidates:
        _assert_compatible_source(citation_clock, candidate, path=label)
