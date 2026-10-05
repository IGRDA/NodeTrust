"""Bounded public artifact assembly and narrow sealed-evaluator pass-through."""

from __future__ import annotations

import base64
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePath
from typing import Protocol, cast

from nodetrust_evals import assemble_m1_run_artifact

_MAX_EVIDENCE_ARTIFACTS = 10_000


class AggregateScorer(Protocol):
    """The only permitted interface to sealed evaluation."""

    def score(self, *, run_artifact: str) -> Mapping[str, object]: ...


def score_artifact(scorer: object, *, run_artifact: str) -> Mapping[str, object]:
    """Return aggregate metrics and categories without forwarding case-level data.

    The real `scorer` (`nodetrust_cli.runtime.RuntimeScorer`) already returns exactly
    `nodetrust_evals.ingest_sealed_result`'s validated shape (006-RH-027) — this only re-selects
    the two fields this CLI surface actually renders, rather than trusting an arbitrary
    `AggregateScorer` implementation's extra fields unchecked.
    """

    scored = cast(AggregateScorer, scorer).score(run_artifact=run_artifact)
    required = ("metrics", "failure_categories")
    missing = tuple(field for field in required if field not in scored)
    if missing:
        raise ValueError("sealed scorer omitted aggregate fields: " + ", ".join(missing))
    return {field: scored[field] for field in required}


def assemble_artifact(
    snapshot: Mapping[str, object],
    *,
    output_path: str,
) -> Mapping[str, object]:
    """Assemble one artifact from a single closed public API snapshot.

    The operator process receives evidence only long enough to stage immutable regular
    files for the public, capability-free assembler.  It neither opens a database nor
    invokes the sealed scorer.
    """

    bundle = _mapping(snapshot, "evaluation artifact input")
    run_envelope = _mapping(bundle.get("run_envelope"), "run envelope")
    observed_status = _mapping(bundle.get("observed_status"), "observed status")
    run_records = _mapping_sequence(bundle.get("public_run_records"), "public run records")
    evaluation_records = _mapping_sequence(
        bundle.get("public_evaluation_records"), "public evaluation records"
    )
    evidence_artifacts = _mapping_sequence(
        bundle.get("evidence_artifacts"), "evidence artifacts"
    )
    if len(evidence_artifacts) > _MAX_EVIDENCE_ARTIFACTS:
        raise ValueError("evaluation artifact input exceeds the evidence-artifact bound")

    with tempfile.TemporaryDirectory(prefix="nodetrust-eval-assembly-") as temporary_root:
        retained_root = Path(temporary_root)
        _stage_evidence_artifacts(retained_root, evidence_artifacts)
        destination = assemble_m1_run_artifact(
            run_envelope=run_envelope,
            observed_status=observed_status,
            public_run_records=run_records,
            public_evaluation_records=evaluation_records,
            retained_evidence_root=retained_root,
            output_path=output_path,
        )
    run_id = observed_status.get("run_id")
    if not isinstance(run_id, str):
        raise ValueError("observed status run identity is invalid")
    return {"status": "assembled", "run_id": run_id, "artifact_path": str(destination)}


def _stage_evidence_artifacts(root: Path, entries: tuple[Mapping[str, object], ...]) -> None:
    """Write decoded public evidence as immutable, non-symlinked local files."""

    for entry in entries:
        relative_path = _safe_evidence_relative_path(entry.get("relative_path"))
        encoded = entry.get("content_base64")
        if not isinstance(encoded, str):
            raise ValueError("evidence artifact content must be base64 text")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as error:
            raise ValueError("evidence artifact content is not valid base64") from error

        destination = root.joinpath(*relative_path.parts)
        _make_safe_parent(root, destination.parent)
        _write_immutable_regular_file(destination, content)


def _safe_evidence_relative_path(value: object) -> PurePath:
    if not isinstance(value, str) or not value:
        raise ValueError("evidence artifact path is invalid")
    relative_path = PurePath(value)
    if (
        relative_path.is_absolute()
        or not relative_path.parts
        or any(part in ("", ".", "..") for part in relative_path.parts)
        or "\\" in value
        or "\x00" in value
    ):
        raise ValueError("evidence artifact path escapes the temporary root")
    return relative_path


def _make_safe_parent(root: Path, parent: Path) -> None:
    try:
        parent.mkdir(parents=True, exist_ok=True)
        current = root
        for part in parent.relative_to(root).parts:
            current /= part
            if current.is_symlink() or not current.is_dir():
                raise ValueError("evidence artifact parent must be a directory, not a symlink")
    except OSError as error:
        raise ValueError("evidence artifact parent cannot be created") from error


def _write_immutable_regular_file(destination: Path, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(destination, flags, 0o444)
    except FileExistsError as error:
        raise ValueError("evidence artifact path is duplicated or not a regular file") from error
    except OSError as error:
        raise ValueError("evidence artifact cannot be staged") from error
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(destination, 0o444)
    except OSError as error:
        raise ValueError("evidence artifact cannot be staged") from error


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{label} must be one JSON object")
    return cast(Mapping[str, object], value)


def _mapping_sequence(value: object, label: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a JSON array")
    return tuple(_mapping(item, label) for item in value)
