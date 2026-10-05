"""Executable OPS-004 contract for the M1 one-company configuration baselines.

The target-set digest identifies the named one-company fixture; cardinality remains a
property of that retained fixture rather than an invented RunConfig field. Credential
resolution and physical recovery-media verification are deliberately outside this contract.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NamedTuple, Protocol, cast

import pytest

JsonObject = dict[str, Any]
PathPart = str | int

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CONFIG_DIRECTORY = REPOSITORY_ROOT / "experiments" / "configs"
CONFIG_PATHS = {
    "synthetic": CONFIG_DIRECTORY / "m1-synthetic.json",
    "live": CONFIG_DIRECTORY / "m1-live.json",
}
SOURCE_POLICY_PATH = CONFIG_DIRECTORY / "m1-source-policy.json"
MODEL_ASSIGNMENTS_PATH = CONFIG_DIRECTORY / "m1-model-assignment.json"
EXPECTED_ARTIFACT_PATHS = (
    CONFIG_PATHS["synthetic"],
    CONFIG_PATHS["live"],
    SOURCE_POLICY_PATH,
    MODEL_ASSIGNMENTS_PATH,
)

RUN_CONFIG_SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "run_config.schema.json"
MODEL_ASSIGNMENT_SCHEMA_PATH = (
    REPOSITORY_ROOT / "contracts" / "schema" / "model_assignment.schema.json"
)
WORLD_CLOCK_SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "world_clock.schema.json"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
RUN_CONFIG_SCHEMA_ID = "https://schemas.nodetrust.dev/run_config.schema.json"
MODEL_ASSIGNMENT_SCHEMA_ID = "https://nodetrust.local/schema/model_assignment.schema.json"
WORLD_CLOCK_SCHEMA_ID = "https://nodetrust.local/schema/world_clock.schema.json"

M1_ROLES = (
    "adjudicator",
    "extractor",
    "judge",
    "planner",
    "researcher",
    "resolver",
)
REQUIRED_DENIED_ADAPTERS = frozenset(
    {
        "opensanctions",
        "prelinked_sanctions_graph",
    }
)
MOVING_VERSION_ALIASES = frozenset({"auto", "current", "default", "latest"})
IMMUTABLE_IDENTITY_KEYS = frozenset(
    {
        "adapter_version",
        "canonicalization_version",
        "code_commit",
        "dataset_version",
        "dependency_lock_digest",
        "evidence_bar_version",
        "format_version",
        "mailbox_format_version",
        "migration_version",
        "policy_version",
        "predicate_registry_version",
        "projection_version",
        "recording_set_digest",
        "research_adapter_version",
        "schema_version",
        "sha256",
        "snapshot_digest",
        "target_set_digest",
        "version",
    }
)
BUDGET_FIELDS = frozenset(
    {
        "max_source_requests",
        "max_model_requests",
        "max_tokens",
        "max_cost_microusd",
        "max_run_seconds",
        "max_task_seconds",
    }
)
ZERO_ALLOWED_BUDGET_FIELDS = frozenset({"max_tokens", "max_cost_microusd"})


class _ValidationFailure(Protocol):
    absolute_path: Iterable[PathPart]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _Artifacts(NamedTuple):
    configs: dict[str, JsonObject]
    source_policy: JsonObject
    model_assignments: list[JsonObject]


def _load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        pytest.fail(f"{path.relative_to(REPOSITORY_ROOT)} must be readable JSON: {error}")


def _object(value: object, label: str) -> JsonObject:
    assert isinstance(value, dict), f"{label} must be a JSON object"
    return cast(JsonObject, value)


def _array(value: object, label: str) -> list[Any]:
    assert isinstance(value, list), f"{label} must be a JSON array"
    return value


def _string(value: object, label: str) -> str:
    assert isinstance(value, str) and value.strip(), f"{label} must be a nonblank string"
    return value


def _integer(value: object, label: str, *, positive: bool = False) -> int:
    lower_bound = 1 if positive else 0
    assert isinstance(value, int) and not isinstance(value, bool) and value >= lower_bound, (
        f"{label} must be an integer >= {lower_bound}"
    )
    return value


def _missing_artifacts() -> tuple[Path, ...]:
    return tuple(path for path in EXPECTED_ARTIFACT_PATHS if not path.is_file())


@pytest.fixture(scope="module")
def m1_artifacts() -> _Artifacts:
    missing = _missing_artifacts()
    if missing:
        pytest.skip("the dedicated artifact-presence test owns the intentional OPS-004 red")

    configs = {mode: _object(_load_json(path), path.name) for mode, path in CONFIG_PATHS.items()}
    source_policy = _object(_load_json(SOURCE_POLICY_PATH), SOURCE_POLICY_PATH.name)
    raw_assignments = _array(_load_json(MODEL_ASSIGNMENTS_PATH), MODEL_ASSIGNMENTS_PATH.name)
    model_assignments = [
        _object(assignment, f"{MODEL_ASSIGNMENTS_PATH.name}[{index}]")
        for index, assignment in enumerate(raw_assignments)
    ]
    return _Artifacts(configs, source_policy, model_assignments)


def _load_schemas() -> tuple[JsonObject, JsonObject, JsonObject]:
    return (
        _object(_load_json(RUN_CONFIG_SCHEMA_PATH), RUN_CONFIG_SCHEMA_PATH.name),
        _object(_load_json(MODEL_ASSIGNMENT_SCHEMA_PATH), MODEL_ASSIGNMENT_SCHEMA_PATH.name),
        _object(_load_json(WORLD_CLOCK_SCHEMA_PATH), WORLD_CLOCK_SCHEMA_PATH.name),
    )


def _validator(schema: JsonObject) -> _SchemaValidator:
    run_schema, assignment_schema, clock_schema = _load_schemas()
    try:
        jsonschema_module = import_module("jsonschema")
        referencing_module = import_module("referencing")
    except ModuleNotFoundError as error:
        pytest.fail(f"ARC-008 must provide the JSON Schema contract harness: {error}")

    validator_class = getattr(jsonschema_module, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(validator_class, "check_schema"))
    validator_factory = cast(Callable[..., object], validator_class)
    format_checker_factory = cast(Callable[[], object], getattr(jsonschema_module, "FormatChecker"))
    registry_factory = cast(Callable[[], object], getattr(referencing_module, "Registry"))
    resource_class = getattr(referencing_module, "Resource")
    resource_from_contents = cast(
        Callable[[object], object], getattr(resource_class, "from_contents")
    )

    schemas = (run_schema, assignment_schema, clock_schema)
    for registered_schema in schemas:
        check_schema(registered_schema)
    check_schema(schema)

    resources = [
        (
            _string(registered_schema.get("$id"), "registered schema $id"),
            resource_from_contents(registered_schema),
        )
        for registered_schema in schemas
    ]
    registry = registry_factory()
    with_resources = cast(
        Callable[[Iterable[tuple[str, object]]], object],
        getattr(registry, "with_resources"),
    )
    registry = with_resources(resources)
    return cast(
        _SchemaValidator,
        validator_factory(
            schema,
            registry=registry,
            format_checker=format_checker_factory(),
        ),
    )


def _validation_errors(validator: _SchemaValidator, instance: object) -> tuple[str, ...]:
    return tuple(
        sorted(
            f"/{'/'.join(str(part) for part in error.absolute_path)} "
            f"[{error.validator}]: {error.message}"
            for error in validator.iter_errors(instance)
        )
    )


def _pointer_value(document: object, pointer: str) -> object:
    assert pointer.startswith("/") and "~" not in pointer, f"unsupported pointer: {pointer}"
    current = document
    for part in pointer[1:].split("/"):
        current = _object(current, pointer)[part]
    return current


def _assert_stable_ordering(config: JsonObject, run_schema: JsonObject) -> None:
    hash_contract = _object(run_schema.get("x-nodetrust-config-hash"), "config hash contract")
    rules = _array(hash_contract.get("stable_ordering"), "stable_ordering")
    for index, raw_rule in enumerate(rules):
        rule = _object(raw_rule, f"stable_ordering[{index}]")
        pointer = _string(rule.get("path"), f"stable_ordering[{index}].path")
        key = _string(rule.get("key"), f"stable_ordering[{index}].key")
        values = _array(_pointer_value(config, pointer), pointer)
        keys: list[str | int] = []
        for value in values:
            candidate = value if key == "$value" else _object(value, pointer).get(key)
            assert isinstance(candidate, (str, int)) and not isinstance(candidate, bool)
            keys.append(candidate)
        assert len(keys) == len(set(keys)), f"{pointer} ordering keys must be unique"
        assert keys == sorted(keys), f"{pointer} must use stable {key!r} ordering"


def _canonical_hash_projection(config: JsonObject, run_schema: JsonObject) -> bytes:
    hash_contract = _object(run_schema.get("x-nodetrust-config-hash"), "config hash contract")
    projection_paths = _array(hash_contract.get("projection"), "config hash projection")
    projected: JsonObject = {}
    for raw_pointer in projection_paths:
        pointer = _string(raw_pointer, "config hash projection pointer")
        parts = pointer[1:].split("/") if pointer.startswith("/") else []
        assert len(parts) == 1, f"baseline hash oracle expects a top-level pointer: {pointer}"
        projected[parts[0]] = _pointer_value(config, pointer)

    try:
        rfc8785_module = import_module("rfc8785")
    except ModuleNotFoundError as error:
        pytest.fail(f"ARC-008 must provide the RFC 8785 canonicalization harness: {error}")
    canonicalize = cast(Callable[[object], bytes], getattr(rfc8785_module, "dumps"))
    return canonicalize(projected)


def _iter_named_values(
    value: object, path: tuple[str, ...] = ()
) -> Iterable[tuple[tuple[str, ...], str, object]]:
    if isinstance(value, dict):
        for raw_key, child in value.items():
            key = str(raw_key)
            yield (*path, key), key, child
            yield from _iter_named_values(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _iter_named_values(child, (*path, str(index)))


def _assignments(config: JsonObject) -> list[JsonObject]:
    return [
        _object(value, f"model_assignments[{index}]")
        for index, value in enumerate(_array(config.get("model_assignments"), "model_assignments"))
    ]


def _source_policy(config: JsonObject) -> JsonObject:
    return _object(config.get("source_policy"), "source_policy")


def _semaphores(config: JsonObject) -> JsonObject:
    return _object(config.get("semaphores"), "semaphores")


def test_ops_004_m1_configuration_artifacts_exist_together() -> None:
    missing = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in _missing_artifacts()]
    assert not missing, (
        "OPS-004 requires the two full M1 baselines and both shared fragments; missing: "
        + ", ".join(missing)
    )


def test_ops_004_shared_fragments_are_embedded_without_drift(
    m1_artifacts: _Artifacts,
) -> None:
    for mode, config in m1_artifacts.configs.items():
        assert _source_policy(config) == m1_artifacts.source_policy, (
            f"{mode} source_policy drifted from m1-source-policy.json"
        )
        assert _assignments(config) == m1_artifacts.model_assignments, (
            f"{mode} model_assignments drifted from m1-model-assignment.json"
        )


@pytest.mark.parametrize("mode", ("synthetic", "live"))
def test_ops_004_m1_baselines_validate_as_closed_run_configs(
    m1_artifacts: _Artifacts,
    mode: str,
) -> None:
    run_schema, _, _ = _load_schemas()
    assert run_schema.get("$schema") == DRAFT_2020_12
    assert run_schema.get("$id") == RUN_CONFIG_SCHEMA_ID
    errors = _validation_errors(_validator(run_schema), m1_artifacts.configs[mode])
    assert not errors, f"{mode} RunConfig is invalid:\n" + "\n".join(errors)


def test_ops_004_each_shared_model_assignment_validates_standalone(
    m1_artifacts: _Artifacts,
) -> None:
    _, assignment_schema, _ = _load_schemas()
    assert assignment_schema.get("$id") == MODEL_ASSIGNMENT_SCHEMA_ID
    validator = _validator(assignment_schema)
    failures = {
        index: errors
        for index, assignment in enumerate(m1_artifacts.model_assignments)
        if (errors := _validation_errors(validator, assignment))
    }
    assert not failures, f"invalid shared model assignments: {failures!r}"


@pytest.mark.parametrize("mode", ("synthetic", "live"))
def test_ops_004_config_hash_matches_the_declared_canonical_projection(
    m1_artifacts: _Artifacts,
    mode: str,
) -> None:
    run_schema, _, _ = _load_schemas()
    config = m1_artifacts.configs[mode]
    _assert_stable_ordering(config, run_schema)
    calculated = hashlib.sha256(_canonical_hash_projection(config, run_schema)).hexdigest()
    assert config.get("config_hash") == calculated, (
        f"{mode} config_hash must cover the complete RFC 8785 projection"
    )


@pytest.mark.parametrize(
    ("mode", "provenance_kind"),
    (
        ("synthetic", "scenario"),
        ("live", "injected"),
    ),
)
def test_ops_004_world_clock_mode_and_any_replay_are_explicit_and_fail_closed(
    m1_artifacts: _Artifacts,
    mode: str,
    provenance_kind: str,
) -> None:
    config = m1_artifacts.configs[mode]
    clock = _object(config.get("world_clock"), f"{mode}.world_clock")
    provenance = _object(clock.get("provenance"), f"{mode}.world_clock.provenance")
    recording = _object(config.get("recording"), f"{mode}.recording")

    assert clock.get("mode") == mode
    assert provenance.get("kind") == provenance_kind
    _integer(clock.get("seed"), f"{mode}.world_clock.seed")
    if recording.get("mode") == "replay":
        orchestration = _object(config.get("orchestration"), f"{mode}.orchestration")
        assert recording.get("network_policy") == "deny"
        assert recording.get("on_miss") == "incomplete"
        assert recording.get("capture_responses") is False
        assert orchestration.get("concurrency_mode") == "deterministic"


@pytest.mark.parametrize("mode", ("synthetic", "live"))
def test_ops_004_every_budget_is_an_explicit_typed_input(
    m1_artifacts: _Artifacts,
    mode: str,
) -> None:
    budgets = _object(m1_artifacts.configs[mode].get("budgets"), f"{mode}.budgets")
    assert set(budgets) == BUDGET_FIELDS
    for field in sorted(BUDGET_FIELDS):
        _integer(
            budgets[field],
            f"{mode}.budgets.{field}",
            positive=field not in ZERO_ALLOWED_BUDGET_FIELDS,
        )


@pytest.mark.parametrize("mode", ("synthetic", "live"))
def test_ops_004_source_policy_is_denied_by_name_and_rate_limited_by_source(
    m1_artifacts: _Artifacts,
    mode: str,
) -> None:
    config = m1_artifacts.configs[mode]
    policy = _source_policy(config)
    raw_adapters = _array(policy.get("adapters"), f"{mode}.source_policy.adapters")
    adapters = [
        _object(value, f"{mode}.source_policy.adapters[{index}]")
        for index, value in enumerate(raw_adapters)
    ]
    adapter_names = [_string(adapter.get("adapter"), "source adapter") for adapter in adapters]
    enabled = {
        name
        for name, adapter in zip(adapter_names, adapters, strict=True)
        if adapter.get("enabled") is True
    }
    denied = {
        _string(value, f"{mode}.source_policy.denied_adapters")
        for value in _array(policy.get("denied_adapters"), "denied_adapters")
    }
    assert REQUIRED_DENIED_ADAPTERS <= denied
    assert not set(adapter_names) & REQUIRED_DENIED_ADAPTERS

    semaphore_config = _semaphores(config)
    _integer(
        semaphore_config.get("global_research"),
        f"{mode}.semaphores.global_research",
        positive=True,
    )
    _integer(
        semaphore_config.get("model_calls"),
        f"{mode}.semaphores.model_calls",
        positive=True,
    )
    raw_per_source = _array(semaphore_config.get("per_source"), f"{mode}.semaphores.per_source")
    per_source = [
        _object(value, f"{mode}.semaphores.per_source[{index}]")
        for index, value in enumerate(raw_per_source)
    ]
    semaphore_names = [
        _string(entry.get("adapter"), "source semaphore adapter") for entry in per_source
    ]
    assert len(semaphore_names) == len(set(semaphore_names))
    semaphore_name_set = set(semaphore_names)
    assert enabled <= semaphore_name_set, "every enabled source needs a Source-port semaphore"
    assert semaphore_name_set <= set(adapter_names), (
        "every Source-port semaphore must name a configured source adapter"
    )
    for index, entry in enumerate(per_source):
        _integer(
            entry.get("max_concurrency"),
            f"{mode}.semaphores.per_source[{index}].max_concurrency",
            positive=True,
        )
        _integer(
            entry.get("requests_per_minute"),
            f"{mode}.semaphores.per_source[{index}].requests_per_minute",
            positive=True,
        )


@pytest.mark.parametrize("mode", ("synthetic", "live"))
def test_ops_004_model_roster_is_complete_seeded_and_provider_independent(
    m1_artifacts: _Artifacts,
    mode: str,
) -> None:
    assignments = _assignments(m1_artifacts.configs[mode])
    roles = [_string(assignment.get("role"), "model role") for assignment in assignments]
    assert roles == list(M1_ROLES)
    by_role = {cast(str, assignment["role"]): assignment for assignment in assignments}
    assert len(by_role) == len(M1_ROLES)
    assert by_role["extractor"].get("provider") != by_role["judge"].get("provider")

    for role in M1_ROLES:
        assignment = by_role[role]
        _string(assignment.get("provider"), f"{mode}.{role}.provider")
        _string(assignment.get("model"), f"{mode}.{role}.model")
        _string(assignment.get("version"), f"{mode}.{role}.version")
        assert assignment.get("fallback_policy") == "forbid"
        parameters = _object(assignment.get("parameters"), f"{mode}.{role}.parameters")
        _integer(parameters.get("seed"), f"{mode}.{role}.parameters.seed")


@pytest.mark.parametrize("mode", ("synthetic", "live"))
def test_ops_004_all_semantic_versions_and_digests_are_immutable(
    m1_artifacts: _Artifacts,
    mode: str,
) -> None:
    config = m1_artifacts.configs[mode]
    found_keys: set[str] = set()
    for path, key, value in _iter_named_values(config):
        if key not in IMMUTABLE_IDENTITY_KEYS:
            continue
        found_keys.add(key)
        identity = _string(value, "/".join(path))
        assert identity.casefold() not in MOVING_VERSION_ALIASES, (
            f"/{'/'.join(path)} must pin an immutable identity"
        )
    assert IMMUTABLE_IDENTITY_KEYS <= found_keys


def test_ops_004_both_modes_name_the_same_content_addressed_company_baseline(
    m1_artifacts: _Artifacts,
) -> None:
    synthetic = m1_artifacts.configs["synthetic"]
    live = m1_artifacts.configs["live"]
    synthetic_scope = _object(synthetic.get("scope"), "synthetic.scope")
    live_scope = _object(live.get("scope"), "live.scope")
    assert synthetic_scope.get("target_set_digest") == live_scope.get("target_set_digest")


def test_ops_004_schema_reference_ids_match_the_registered_contracts() -> None:
    run_schema, assignment_schema, clock_schema = _load_schemas()
    assert run_schema.get("$id") == RUN_CONFIG_SCHEMA_ID
    assert assignment_schema.get("$id") == MODEL_ASSIGNMENT_SCHEMA_ID
    assert clock_schema.get("$id") == WORLD_CLOCK_SCHEMA_ID

    references = tuple(_iter_references(run_schema))
    assert MODEL_ASSIGNMENT_SCHEMA_ID in references
    assert WORLD_CLOCK_SCHEMA_ID in references
    assert all(
        reference.startswith("#")
        or reference in {MODEL_ASSIGNMENT_SCHEMA_ID, WORLD_CLOCK_SCHEMA_ID}
        for reference in references
    )


def _iter_references(value: object) -> Iterable[str]:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if key == "$ref" and isinstance(child, str):
                yield child
            else:
                yield from _iter_references(child)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            yield from _iter_references(child)
