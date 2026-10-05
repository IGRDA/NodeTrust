"""MIL-1 configs name real, content-addressed runtime assets before launch.

The CTR-015 schemas deliberately accept nonblank identifiers so future adapters and
models do not require schema changes.  OPS-004 readiness is stricter: a runnable
configuration cannot spend a budget against a sentinel identity or an empty asset.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urldefrag, urlparse
from uuid import UUID

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CONFIG_ROOT = REPOSITORY_ROOT / "experiments" / "configs"

RUN_CONFIGS = (
    CONFIG_ROOT / "m1-synthetic.json",
    CONFIG_ROOT / "m1-live.json",
)
SOURCE_CONFIGS = (*RUN_CONFIGS, CONFIG_ROOT / "m1-source-policy.json")
MODEL_CONFIGS = (*RUN_CONFIGS, CONFIG_ROOT / "m1-model-assignment.json")
ALL_M1_CONFIGS = (
    *RUN_CONFIGS,
    CONFIG_ROOT / "m1-source-policy.json",
    CONFIG_ROOT / "m1-model-assignment.json",
)

UNIMPLEMENTED_VERSION = "0.0.0-unimplemented"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
EMPTY_OR_PLACEHOLDER_DIGESTS = {
    "0" * 64,
    *(
        hashlib.sha256(payload).hexdigest()
        for payload in (b"", b"\n", b'""', b"[]", b"{}", b"null")
    ),
}
ASSET_DIGEST_FIELDS = {
    "config_hash",
    "dataset_version",
    "dependency_lock_digest",
    "recording_set_digest",
    "sha256",
    "snapshot_digest",
    "target_set_digest",
}
UNRESOLVED_SUBSTRINGS = (
    "empty-snapshot",
    "example-only",
    "placeholder",
    "replace-me",
    "tbd",
    "todo",
    "unimplemented",
)
UNRESOLVED_WHOLE_VALUES = {"auto", "current", "default", "latest", "unknown"}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _leaf_values(value: Any, pointer: str = "$") -> Iterator[tuple[str, Any]]:
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield from _leaf_values(child, f"{pointer}/{key}")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, child in enumerate(value):
            yield from _leaf_values(child, f"{pointer}/{index}")
    else:
        yield pointer, value


def _digest_values(value: Any, pointer: str = "$") -> Iterator[tuple[str, Any]]:
    if isinstance(value, Mapping):
        for key, child in value.items():
            child_pointer = f"{pointer}/{key}"
            if key in ASSET_DIGEST_FIELDS:
                yield child_pointer, child
            yield from _digest_values(child, child_pointer)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, child in enumerate(value):
            yield from _digest_values(child, f"{pointer}/{index}")


def _is_unresolved(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return True
    normalized = value.strip().casefold()
    return normalized in UNRESOLVED_WHOLE_VALUES or any(
        marker in normalized for marker in UNRESOLVED_SUBSTRINGS
    )


def _repository_asset(reference: str) -> tuple[Path | None, str | None]:
    defragmented, _ = urldefrag(reference)
    parsed = urlparse(defragmented)
    if parsed.scheme or not defragmented:
        return None, "must be a repository-relative asset path"

    candidate = (REPOSITORY_ROOT / defragmented).resolve()
    try:
        candidate.relative_to(REPOSITORY_ROOT)
    except ValueError:
        return None, "must remain inside the repository"
    if not candidate.is_file():
        return None, f"does not exist: {defragmented}"
    return candidate, None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _models(document: Any) -> list[Mapping[str, Any]]:
    assignments = document if isinstance(document, list) else document["model_assignments"]
    if not isinstance(assignments, list) or not all(
        isinstance(assignment, Mapping) for assignment in assignments
    ):
        raise TypeError("model assignments must be an array of objects")
    return assignments


def _source_policy(document: Any) -> Mapping[str, Any]:
    if not isinstance(document, Mapping):
        raise TypeError("source policy document must be an object")
    policy = document.get("source_policy", document)
    if not isinstance(policy, Mapping):
        raise TypeError("source policy must be an object")
    return policy


@pytest.mark.parametrize("config_path", ALL_M1_CONFIGS, ids=lambda path: path.stem)
def test_no_m1_config_contains_the_unimplemented_version_sentinel(config_path: Path) -> None:
    """A schema-valid sentinel is still forbidden in anything declared runnable."""
    offenders = [
        pointer
        for pointer, value in _leaf_values(_load(config_path))
        if value == UNIMPLEMENTED_VERSION
    ]

    assert not offenders, (
        f"{config_path.relative_to(REPOSITORY_ROOT)} still contains "
        f"{UNIMPLEMENTED_VERSION!r} at: {', '.join(offenders)}"
    )


@pytest.mark.parametrize("config_path", ALL_M1_CONFIGS, ids=lambda path: path.stem)
def test_m1_asset_digests_do_not_identify_empty_or_placeholder_content(
    config_path: Path,
) -> None:
    """An empty corpus/snapshot is not evidence that the MIL-1 path is runnable."""
    problems: list[str] = []
    for pointer, value in _digest_values(_load(config_path)):
        if not isinstance(value, str) or SHA256.fullmatch(value) is None:
            problems.append(f"{pointer} is not a lowercase SHA-256 digest")
        elif value in EMPTY_OR_PLACEHOLDER_DIGESTS:
            problems.append(f"{pointer} identifies canonical empty/placeholder content")

    assert not problems, f"{config_path.relative_to(REPOSITORY_ROOT)}: " + "; ".join(problems)


@pytest.mark.parametrize("config_path", MODEL_CONFIGS, ids=lambda path: path.stem)
def test_m1_model_and_prompt_identities_resolve_to_real_assets(config_path: Path) -> None:
    problems: list[str] = []
    for index, assignment in enumerate(_models(_load(config_path))):
        role = assignment.get("role", f"index-{index}")
        prefix = f"{role}"
        for field in ("provider", "model", "version"):
            if _is_unresolved(assignment.get(field)):
                problems.append(f"{prefix}.{field} is unresolved")

        prompt = assignment.get("prompt", {})
        prompt_path = prompt.get("path")
        if _is_unresolved(prompt_path):
            problems.append(f"{prefix}.prompt.path is unresolved")
        elif isinstance(prompt_path, str):
            asset, error = _repository_asset(prompt_path)
            if error is not None:
                problems.append(f"{prefix}.prompt.path {error}")
            elif asset is not None and prompt.get("sha256") != _sha256(asset):
                problems.append(f"{prefix}.prompt.sha256 does not match {prompt_path}")
        if _is_unresolved(prompt.get("version")):
            problems.append(f"{prefix}.prompt.version is unresolved")

    assert not problems, f"{config_path.relative_to(REPOSITORY_ROOT)}: " + "; ".join(problems)


@pytest.mark.parametrize("config_path", MODEL_CONFIGS, ids=lambda path: path.stem)
def test_m1_schema_identities_match_the_committed_contract_assets(config_path: Path) -> None:
    problems: list[str] = []
    for index, assignment in enumerate(_models(_load(config_path))):
        role = assignment.get("role", f"index-{index}")
        identity = assignment.get("schema", {})
        schema_id = identity.get("id")
        if _is_unresolved(schema_id) or not isinstance(schema_id, str):
            problems.append(f"{role}.schema.id is unresolved")
            continue

        filename = Path(urlparse(schema_id).path).name
        asset = REPOSITORY_ROOT / "contracts" / "schema" / filename
        if not filename or not asset.is_file():
            problems.append(f"{role}.schema.id has no committed contract asset")
            continue

        contract = _load(asset)
        if contract.get("$id") != schema_id:
            problems.append(f"{role}.schema.id does not match {asset.relative_to(REPOSITORY_ROOT)}")
        if identity.get("sha256") != _sha256(asset):
            problems.append(
                f"{role}.schema.sha256 does not match {asset.relative_to(REPOSITORY_ROOT)}"
            )
        if _is_unresolved(identity.get("version")):
            problems.append(f"{role}.schema.version is unresolved")

    assert not problems, f"{config_path.relative_to(REPOSITORY_ROOT)}: " + "; ".join(problems)


@pytest.mark.parametrize("config_path", SOURCE_CONFIGS, ids=lambda path: path.stem)
def test_every_enabled_m1_source_has_a_resolved_identity(config_path: Path) -> None:
    policy = _source_policy(_load(config_path))
    problems: list[str] = []
    if _is_unresolved(policy.get("policy_version")):
        problems.append("source_policy.policy_version is unresolved")
    for index, adapter in enumerate(policy.get("adapters", [])):
        if not adapter.get("enabled"):
            continue
        for field in ("adapter", "version"):
            if _is_unresolved(adapter.get(field)):
                problems.append(f"source_policy.adapters[{index}].{field} is unresolved")

    assert not problems, f"{config_path.relative_to(REPOSITORY_ROOT)}: " + "; ".join(problems)


def test_the_synthetic_world_clock_names_a_real_versioned_scenario() -> None:
    provenance = _load(RUN_CONFIGS[0])["world_clock"]["provenance"]
    problems: list[str] = []
    reference = provenance.get("reference")
    if _is_unresolved(reference):
        problems.append("world_clock.provenance.reference is unresolved")
    elif isinstance(reference, str):
        try:
            scenario_id = UUID(reference)
        except ValueError:
            problems.append("world_clock.provenance.reference is not a UUID")
        else:
            if str(scenario_id) != reference:
                problems.append("world_clock.provenance.reference is not canonical UUID text")
            else:
                descriptor_reference = f"experiments/scenarios/{reference}.replay.json"
                descriptor_path, descriptor_error = _repository_asset(descriptor_reference)
                if descriptor_error is not None:
                    problems.append(f"scenario replay descriptor {descriptor_error}")
                elif descriptor_path is not None:
                    descriptor = _load(descriptor_path)
                    run_input = descriptor.get("run_input", {})
                    if run_input.get("typed_input") != {"scenario_id": reference}:
                        problems.append("scenario replay descriptor does not select the identity")

                scenario_reference = f"experiments/scenarios/{reference}.json"
                scenario_path, scenario_error = _repository_asset(scenario_reference)
                if scenario_error is not None:
                    problems.append(f"scenario asset {scenario_error}")
                elif scenario_path is not None and _load(scenario_path).get("scenario_id") != reference:
                    problems.append("scenario asset does not carry the selected identity")
    if _is_unresolved(provenance.get("version")):
        problems.append("world_clock.provenance.version is unresolved")

    assert not problems, "m1-synthetic.json: " + "; ".join(problems)


@pytest.mark.parametrize("config_path", RUN_CONFIGS, ids=lambda path: path.stem)
def test_m1_mailbox_projection_and_orchestration_identities_are_resolved(
    config_path: Path,
) -> None:
    config = _load(config_path)
    fields = {
        "orchestration.adapter": config["orchestration"].get("adapter"),
        "orchestration.adapter_version": config["orchestration"].get("adapter_version"),
        "orchestration.research_adapter": config["orchestration"].get("research_adapter"),
        "orchestration.research_adapter_version": config["orchestration"].get(
            "research_adapter_version"
        ),
        "storage.mailbox_format_version": config["storage"].get("mailbox_format_version"),
        "storage.projection_version": config["storage"].get("projection_version"),
    }
    unresolved = [name for name, value in fields.items() if _is_unresolved(value)]

    assert not unresolved, (
        f"{config_path.relative_to(REPOSITORY_ROOT)} has unresolved runtime identities: "
        + ", ".join(unresolved)
    )


@pytest.mark.parametrize("config_path", RUN_CONFIGS, ids=lambda path: path.stem)
def test_m1_dependency_lock_digest_matches_the_committed_lockfile(config_path: Path) -> None:
    config = _load(config_path)
    expected = _sha256(REPOSITORY_ROOT / "uv.lock")

    assert config["software"]["dependency_lock_digest"] == expected, (
        f"{config_path.relative_to(REPOSITORY_ROOT)} does not identify the committed uv.lock"
    )
