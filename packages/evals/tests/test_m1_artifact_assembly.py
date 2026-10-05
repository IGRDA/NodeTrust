"""T429 contract tests for the closed MIL-1 scorer-artifact boundary.

The assembler is deliberately exercised through the package's public surface.  Inputs are
the observed completed run, public records, and immutable retained evidence; no repository,
database, network, or scorer capability is available to the boundary.
"""

from __future__ import annotations

import builtins
import importlib
import json
import socket
import stat
import subprocess
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

import pytest

RUN_ID = "10000000-0000-4000-8000-000000000429"
OTHER_RUN_ID = "20000000-0000-4000-8000-000000000429"
CONFIG_HASH = "a" * 64
SEMANTIC_DIGEST = "b" * 64
DATASET = {"dataset_id": "mil-1-public", "dataset_version": "2026-09-09"}
EVIDENCE_ID = "evidence:10000000-0000-4000-8000-000000000429"
EVIDENCE_ARTIFACT_ID = "30000000-0000-4000-8000-000000000429"
EVIDENCE_RELATIVE_PATH = "evidence/30000000-0000-4000-8000-000000000429.json"
SECRET_SENTINEL = "sk-live-T429-must-never-cross-boundary"
GOLD_SENTINEL = "sealed-gold-label-T429-must-never-cross-boundary"


_PUBLIC_MODULE = importlib.import_module("nodetrust_evals")
_ASSEMBLER = getattr(_PUBLIC_MODULE, "assemble_m1_run_artifact", None)


def _canonical_bytes(value: object) -> bytes:
    """Canonical encoding for the restricted scalar values used by this contract test."""

    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _evidence_bytes() -> bytes:
    source_text = "Example Parent owns 75 percent of Example Subsidiary."
    evidence = {
        "schema_version": "1.0.0",
        "evidence_id": EVIDENCE_ID,
        "document_version_id": "40000000-0000-4000-8000-000000000429",
        "source_id": "50000000-0000-4000-8000-000000000429",
        "published_at": "2026-09-09T00:00:00Z",
        "effective_at": "2026-09-09T00:00:00Z",
        "fetched_at": "2026-09-09T01:00:00Z",
        "recorded_at": "2026-09-09T01:01:00Z",
        "document": {
            "content": source_text,
            "content_sha256": sha256(source_text.encode("utf-8")).hexdigest(),
        },
        "span": {
            "start": 0,
            "end": len(source_text),
            "text": source_text,
            "verdict": "entailed",
        },
    }
    return _canonical_bytes(evidence)


def _completed_run_envelope(evidence: bytes) -> dict[str, Any]:
    evidence_digest = sha256(evidence).hexdigest()
    return {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "attempt_number": 1,
        "predecessor_run_id": None,
        "config_hash": CONFIG_HASH,
        "code_commit": "c" * 40,
        "execution": {"mode": "synthetic"},
        "state": {
            "state": "completed",
            "checkpoint_verification": {
                "checkpoint_id": "60000000-0000-4000-8000-000000000429",
                "recovery_manifest_artifact_id": ("70000000-0000-4000-8000-000000000429"),
                "verified_at": "2026-09-09T01:10:00Z",
                "failure_domain": "physically_distinct_encrypted_local_medium",
                "transaction_high_water_durable": True,
                "artifact_digests_verified": True,
                "postgres_archive_verified": True,
                "closed_manifest_verified": True,
                "encryption_verified": True,
                "distinct_medium_verified": True,
                "second_medium_read_back_verified": True,
                "manifest_published_last": True,
                "directory_synced": True,
            },
        },
        "semantic_projection": {
            "projection_version": "1.0.0",
            "artifact_id": "80000000-0000-4000-8000-000000000429",
            "canonicalization": "RFC8785",
            "digest_algorithm": "sha256",
            "semantic_digest": SEMANTIC_DIGEST,
        },
        "source_snapshot": {
            "snapshot_id": "mil-1-source-snapshot-2026-09-09",
            "digest_algorithm": "sha256",
            "digest": "d" * 64,
        },
        "recording_sets": {
            "source": {
                "recording_set_id": "mil-1-source-recordings-2026-09-09",
                "digest_algorithm": "sha256",
                "digest": "e" * 64,
                "recording_count": 1,
            },
            "model": {
                "recording_set_id": "mil-1-model-recordings-2026-09-09",
                "digest_algorithm": "sha256",
                "digest": "f" * 64,
                "recording_count": 1,
            },
        },
        "coverage": {
            "status": "complete",
            "scope_total": 1,
            "checked": 1,
            "failed": 0,
            "unresolved": 0,
            "open_questions": [],
        },
        "budget": {
            "limits": {
                "max_tokens_in": 1000,
                "max_tokens_out": 1000,
                "max_cost_usd": 10,
                "max_tool_calls": 10,
                "max_wall_seconds": 60,
                "max_fetches_per_source": 2,
            },
            "usage": {
                "tokens_in": 100,
                "tokens_out": 50,
                "cost_usd": 0,
                "tool_calls": 2,
                "wall_seconds": 5,
                "peak_fetches_per_source": 1,
            },
            "status": "within_budget",
            "exhausted_dimensions": [],
        },
        "artifacts": [
            {
                "artifact_type": "semantic_artifact",
                "artifact_id": "80000000-0000-4000-8000-000000000429",
                "digest_algorithm": "sha256",
                "digest": SEMANTIC_DIGEST,
                "size_bytes": 512,
            },
            {
                "artifact_type": "recovery_manifest",
                "artifact_id": "70000000-0000-4000-8000-000000000429",
                "digest_algorithm": "sha256",
                "digest": "1" * 64,
                "size_bytes": 512,
            },
            {
                "artifact_type": "evidence",
                "artifact_id": EVIDENCE_ARTIFACT_ID,
                "digest_algorithm": "sha256",
                "digest": evidence_digest,
                "size_bytes": len(evidence),
            },
        ],
        "telemetry": {
            "trace_id": "2" * 32,
            "provider_request_ids": ["provider-request-T429"],
            "measured_cost_usd": 0,
            "measured_latency_ms": 5000,
        },
        "started_at": "2026-09-09T01:00:00Z",
        "finished_at": "2026-09-09T01:09:00Z",
        "recorded_from": "2026-09-09T01:00:00Z",
        "recorded_to": "2026-09-09T01:09:00Z",
    }


def _observed_status(envelope: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "state": "completed",
        "config_hash": CONFIG_HASH,
        "semantic_digest": SEMANTIC_DIGEST,
        "run_envelope_digest": sha256(_canonical_bytes(envelope)).hexdigest(),
        "dataset": deepcopy(DATASET),
        "evaluation_scope": [{"tier": "T0", "quadrant": "②"}],
    }


def _public_run_record(evidence: bytes) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "record_type": "profile",
        "run_id": RUN_ID,
        "config_hash": CONFIG_HASH,
        "semantic_digest": SEMANTIC_DIGEST,
        "dataset": deepcopy(DATASET),
        "evaluation_scope": [{"tier": "T0", "quadrant": "②"}],
        "facts": [
            {
                "fact_id": "90000000-0000-4000-8000-000000000429",
                "predicate": "owns",
                "subject_id": "a0000000-0000-4000-8000-000000000429",
                "object_id": "b0000000-0000-4000-8000-000000000429",
                "percentage": 75,
                "evidence_refs": [
                    {
                        "evidence_id": EVIDENCE_ID,
                        "artifact_id": EVIDENCE_ARTIFACT_ID,
                        "relative_path": EVIDENCE_RELATIVE_PATH,
                        "digest_algorithm": "sha256",
                        "digest": sha256(evidence).hexdigest(),
                        "size_bytes": len(evidence),
                    }
                ],
            }
        ],
    }


def _public_evaluation_record() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "run_id": RUN_ID,
        "config_hash": CONFIG_HASH,
        "dataset": deepcopy(DATASET),
        "evaluation_started_at": "2026-09-09T01:11:00Z",
        "evaluation_completed_at": "2026-09-09T01:12:00Z",
        "metrics": [
            {
                "metric_name": "evidence_presence_rate",
                "metric_version": "1.0.0",
                "tier": "T0",
                "quadrant": "②",
                "value": {"kind": "number", "value": 1},
                "unit": "ratio",
                "direction": "target",
                "sample_count": 1,
                "evidence_refs": [EVIDENCE_ID],
                "artifact_refs": [],
            }
        ],
    }


@pytest.fixture
def assembly_input(tmp_path: Path) -> dict[str, Any]:
    evidence = _evidence_bytes()
    retained_root = tmp_path / "retained"
    evidence_path = retained_root / EVIDENCE_RELATIVE_PATH
    evidence_path.parent.mkdir(parents=True)
    evidence_path.write_bytes(evidence)
    evidence_path.chmod(0o444)

    envelope = _completed_run_envelope(evidence)
    return {
        "run_envelope": envelope,
        "observed_status": _observed_status(envelope),
        "public_run_records": [_public_run_record(evidence)],
        "public_evaluation_records": [_public_evaluation_record()],
        "retained_evidence_root": retained_root,
    }


@pytest.fixture
def assembler() -> Callable[..., object]:
    if not callable(_ASSEMBLER):
        pytest.skip("the public T429 assembler seam is not implemented yet")
    return cast(Callable[..., object], _ASSEMBLER)


def _assemble(
    assembler: Callable[..., object],
    inputs: Mapping[str, Any],
    output_path: Path,
) -> object:
    return assembler(output_path=output_path, **inputs)


def _assert_rejected_without_publication(
    assembler: Callable[..., object],
    inputs: Mapping[str, Any],
    output_path: Path,
    *message_terms: str,
) -> None:
    original = b"previous-valid-artifact\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(original)

    with pytest.raises(ValueError) as raised:
        _assemble(assembler, inputs, output_path)

    message = str(raised.value).lower()
    assert any(term.lower() in message for term in message_terms), message
    assert output_path.read_bytes() == original
    assert sorted(path.name for path in output_path.parent.iterdir()) == [output_path.name]


def _deny_external_capabilities(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("artifact assembly attempted an external capability")

    monkeypatch.setattr(socket, "socket", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(subprocess, "run", denied)
    monkeypatch.setattr(subprocess, "Popen", denied)

    original_import = builtins.__import__

    def guarded_import(
        name: str,
        globals_: Mapping[str, object] | None = None,
        locals_: Mapping[str, object] | None = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> Any:
        lowered = name.lower()
        if any(token in lowered for token in ("sealed", "opensanctions", "gold")):
            raise AssertionError(f"artifact assembly imported prohibited evaluator data: {name}")
        return original_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)


def test_public_mil1_artifact_assembler_is_exported() -> None:
    assert callable(_ASSEMBLER), (
        "nodetrust_evals must publicly export assemble_m1_run_artifact; callers must not "
        "compose scorer artifacts from package internals"
    )


def test_completed_public_records_publish_one_closed_deterministic_artifact(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _deny_external_capabilities(monkeypatch)
    first = tmp_path / "published-a" / "run-artifact.json"
    second = tmp_path / "published-b" / "run-artifact.json"
    first.parent.mkdir()
    second.parent.mkdir()

    _assemble(assembler, deepcopy(assembly_input), first)
    _assemble(assembler, deepcopy(assembly_input), second)

    first_bytes = first.read_bytes()
    assert first_bytes == second.read_bytes()
    assert stat.S_ISREG(first.stat(follow_symlinks=False).st_mode)
    assert not first.is_symlink()

    document = json.loads(first_bytes)
    assert first_bytes == _canonical_bytes(document)
    assert set(document) == {"manifest", "manifest_digest", "payload"}

    manifest = document["manifest"]
    payload = document["payload"]
    assert manifest["schema_version"] == "1.0.0"
    assert manifest["artifact_type"] == "mil1_run_artifact"
    assert manifest["canonicalization"] == "RFC8785"
    assert manifest["digest_algorithm"] == "sha256"
    assert manifest["run_id"] == RUN_ID
    assert manifest["config_hash"] == CONFIG_HASH
    assert manifest["dataset"] == DATASET
    assert manifest["tier_quadrants"] == [{"tier": "T0", "quadrant": "②"}]
    assert manifest["payload_digest"] == sha256(_canonical_bytes(payload)).hexdigest()
    assert document["manifest_digest"] == sha256(_canonical_bytes(manifest)).hexdigest()

    retained = payload["retained_evidence"]
    assert len(retained) == 1
    assert retained[0]["evidence_id"] == EVIDENCE_ID
    assert retained[0]["artifact_id"] == EVIDENCE_ARTIFACT_ID
    assert retained[0]["digest"] == sha256(_evidence_bytes()).hexdigest()
    assert retained[0]["content"] == json.loads(_evidence_bytes())
    assert str(assembly_input["retained_evidence_root"]) not in first_bytes.decode("utf-8")

    assert list(first.parent.iterdir()) == [first]
    assert list(second.parent.iterdir()) == [second]


def test_transport_secrets_and_sealed_or_gold_fields_never_cross_the_boundary(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    inputs["observed_status"]["transport_metadata"] = {
        "authorization": f"Bearer {SECRET_SENTINEL}",
        "cookie": SECRET_SENTINEL,
    }
    inputs["public_run_records"][0]["diagnostics"] = {
        "api_key": SECRET_SENTINEL,
        "sealed_case": GOLD_SENTINEL,
        "gold_label": GOLD_SENTINEL,
    }
    inputs["public_evaluation_records"][0]["diagnostics"] = {
        "provider_token": SECRET_SENTINEL,
        "reference_answer": GOLD_SENTINEL,
    }
    output = tmp_path / "published" / "sanitized.json"
    output.parent.mkdir()

    _assemble(assembler, inputs, output)

    artifact = output.read_bytes()
    lowered = artifact.lower()
    assert SECRET_SENTINEL.encode() not in artifact
    assert GOLD_SENTINEL.encode() not in artifact
    for prohibited_key in (
        b"authorization",
        b"cookie",
        b"api_key",
        b"provider_token",
        b"sealed_case",
        b"gold_label",
        b"reference_answer",
    ):
        assert prohibited_key not in lowered


@pytest.mark.parametrize(
    ("target", "replacement"),
    [
        ("status", "incomplete"),
        ("envelope", "running"),
    ],
)
def test_only_an_observed_completed_run_can_be_published(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    target: str,
    replacement: str,
) -> None:
    inputs = deepcopy(assembly_input)
    if target == "status":
        inputs["observed_status"]["state"] = replacement
    else:
        inputs["run_envelope"]["state"] = {"state": replacement}
        inputs["observed_status"]["run_envelope_digest"] = sha256(
            _canonical_bytes(inputs["run_envelope"])
        ).hexdigest()

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "completed",
        "state",
    )


@pytest.mark.parametrize(
    ("record_group", "field", "replacement", "terms"),
    [
        ("observed_status", "run_id", OTHER_RUN_ID, ("run", "identity")),
        ("public_run_records", "run_id", OTHER_RUN_ID, ("run", "identity")),
        ("public_evaluation_records", "run_id", OTHER_RUN_ID, ("run", "identity")),
        ("observed_status", "config_hash", "3" * 64, ("config", "identity")),
        ("public_run_records", "config_hash", "3" * 64, ("config", "identity")),
        (
            "public_evaluation_records",
            "config_hash",
            "3" * 64,
            ("config", "identity"),
        ),
        (
            "observed_status",
            "semantic_digest",
            "4" * 64,
            ("semantic", "digest", "identity"),
        ),
        (
            "public_run_records",
            "semantic_digest",
            "4" * 64,
            ("semantic", "digest", "identity"),
        ),
    ],
)
def test_every_public_record_must_name_the_same_run_config_and_semantic_result(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    record_group: str,
    field: str,
    replacement: str,
    terms: tuple[str, ...],
) -> None:
    inputs = deepcopy(assembly_input)
    record = inputs[record_group]
    if isinstance(record, list):
        record = record[0]
    record[field] = replacement

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        *terms,
    )


@pytest.mark.parametrize(
    ("record_group", "field", "replacement"),
    [
        ("observed_status", "dataset_id", "other-dataset"),
        ("public_run_records", "dataset_version", "2099-01-01"),
        ("public_evaluation_records", "dataset_id", "other-dataset"),
    ],
)
def test_dataset_identity_is_exact_across_status_run_and_evaluation_records(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    record_group: str,
    field: str,
    replacement: str,
) -> None:
    inputs = deepcopy(assembly_input)
    record = inputs[record_group]
    if isinstance(record, list):
        record = record[0]
    record["dataset"][field] = replacement

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "dataset",
        "identity",
    )


@pytest.mark.parametrize(
    ("field", "replacement"),
    [("tier", "T1"), ("quadrant", "①"), ("tier", None), ("quadrant", None)],
)
def test_every_metric_has_the_exact_declared_tier_and_quadrant(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    field: str,
    replacement: str | None,
) -> None:
    inputs = deepcopy(assembly_input)
    metric = inputs["public_evaluation_records"][0]["metrics"][0]
    if replacement is None:
        del metric[field]
    else:
        metric[field] = replacement

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        field,
        "evaluation",
        "identity",
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_public_metrics_are_rejected_before_publication(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    value: float,
) -> None:
    inputs = deepcopy(assembly_input)
    inputs["public_evaluation_records"][0]["metrics"][0]["value"]["value"] = value

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "finite",
        "number",
    )


@pytest.mark.parametrize("failure", ["missing", "digest"])
def test_retained_evidence_references_form_a_closed_content_addressed_set(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
    failure: str,
) -> None:
    inputs = deepcopy(assembly_input)
    retained_root: Path = inputs["retained_evidence_root"]
    evidence_path = retained_root / EVIDENCE_RELATIVE_PATH
    if failure == "missing":
        evidence_path.unlink()
    elif failure == "digest":
        evidence_path.chmod(0o644)
        evidence_path.write_bytes(b"changed retained evidence")
        evidence_path.chmod(0o444)
    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "evidence",
        "digest",
        "closed",
        "reference",
    )


def test_unreferenced_retained_material_does_not_enter_the_closed_artifact(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    retained_root: Path = inputs["retained_evidence_root"]
    unreferenced_sentinel = b"unreferenced-private-material-T429"
    extra = retained_root / "evidence" / "unreferenced.json"
    extra.write_bytes(unreferenced_sentinel)
    extra.chmod(0o444)
    output = tmp_path / "published" / "run.json"
    output.parent.mkdir()

    _assemble(assembler, inputs, output)

    artifact = output.read_bytes()
    assert unreferenced_sentinel not in artifact
    retained = json.loads(artifact)["payload"]["retained_evidence"]
    assert [item["evidence_id"] for item in retained] == [EVIDENCE_ID]


def test_path_escaping_evidence_is_rejected_even_when_the_target_exists(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    retained_root: Path = inputs["retained_evidence_root"]
    outside = retained_root.parent / "outside.json"
    outside.write_bytes(_evidence_bytes())
    outside.chmod(0o444)
    inputs["public_run_records"][0]["facts"][0]["evidence_refs"][0]["relative_path"] = (
        "../outside.json"
    )

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "escape",
        "path",
        "root",
    )


def test_symlinked_evidence_is_rejected(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    retained_root: Path = inputs["retained_evidence_root"]
    evidence_path = retained_root / EVIDENCE_RELATIVE_PATH
    outside = retained_root.parent / "immutable-evidence.json"
    outside.write_bytes(evidence_path.read_bytes())
    outside.chmod(0o444)
    evidence_path.unlink()
    evidence_path.symlink_to(outside)

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "symlink",
        "evidence",
    )


def test_writable_retained_evidence_is_rejected_as_mutable(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    evidence_path = inputs["retained_evidence_root"] / EVIDENCE_RELATIVE_PATH
    evidence_path.chmod(0o644)

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "mutable",
        "writable",
        "immutable",
    )


def test_oversized_retained_input_is_refused_before_it_is_read(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    retained_root: Path = inputs["retained_evidence_root"]
    evidence_ref = inputs["public_run_records"][0]["facts"][0]["evidence_refs"][0]
    evidence_path = retained_root / EVIDENCE_RELATIVE_PATH
    evidence_path.chmod(0o644)
    oversized = 1099511627776 + 1
    with evidence_path.open("r+b") as stream:
        stream.truncate(oversized)
    evidence_path.chmod(0o444)
    evidence_ref["size_bytes"] = oversized
    inputs["run_envelope"]["artifacts"][2]["size_bytes"] = oversized

    _assert_rejected_without_publication(
        assembler,
        inputs,
        tmp_path / "published" / "run.json",
        "large",
        "size",
        "bound",
    )


def test_output_escape_and_symlink_are_rejected_without_touching_the_target(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside-output.json"
    outside.write_bytes(b"do-not-replace\n")
    output_parent = tmp_path / "published"
    output_parent.mkdir()
    linked_output = output_parent / "run.json"
    linked_output.symlink_to(outside)

    with pytest.raises(ValueError) as raised:
        _assemble(assembler, assembly_input, linked_output)

    assert any(term in str(raised.value).lower() for term in ("symlink", "output", "path"))
    assert outside.read_bytes() == b"do-not-replace\n"
    assert linked_output.is_symlink()


def test_validation_failure_is_atomic_and_does_not_leave_temporary_material(
    assembler: Callable[..., object],
    assembly_input: dict[str, Any],
    tmp_path: Path,
) -> None:
    inputs = deepcopy(assembly_input)
    inputs["public_evaluation_records"][0]["config_hash"] = "9" * 64
    output = tmp_path / "published" / "run.json"

    _assert_rejected_without_publication(
        assembler,
        inputs,
        output,
        "config",
        "identity",
    )
