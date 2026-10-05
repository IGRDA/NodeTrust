"""Closed, file-backed composition for deterministic multi-day replay."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from importlib import import_module
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from .corpus import DatedReplayCorpus
from .recordings import (
    ExactRecordingSet,
    load_exact_recordings,
    read_bounded_regular_file,
)
from .replay import ReplayOnlyRunner, ReplayResult, RunEnvelope
from .timeline import ReplayTimelineResult, ReplayTimelineRunner

type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]

_MANIFEST_NAME = "manifest.json"
_MAX_COLLECTION_SIZE = 10_000
_SHA256_PREFIX = "sha256:"
_HEX_DIGEST_LENGTH = 64
_DESCRIPTOR_KEYS = frozenset(
    {
        "schema_version",
        "corpus_id",
        "captured_at",
        "corpus_digest",
        "recording_manifest_sha256",
        "start_date",
        "end_date",
        "day_count",
        "days",
    }
)
_DAY_KEYS = frozenset({"simulated_date", "capture_run_id", "run_input"})
_MANIFEST_KEYS = frozenset({"schema_version", "recordings"})
_MANIFEST_ENTRY_KEYS = frozenset({"request_hash", "response_sha256"})
_CHECKPOINT_KEYS = frozenset(
    {
        "schema_version",
        "corpus_digest",
        "recording_manifest_sha256",
        "simulated_date",
        "envelope",
        "semantic_artifact",
        "request_hashes",
        "checkpoint_digest",
    }
)
_ENVELOPE_KEYS = frozenset({"run_id", "mode", "replay_of", "status", "semantic_digest"})


def invoke_file_timeline(
    *,
    corpus_root: Path,
    corpus_path: str,
    recordings_root: Path,
    checkpoints_root: Path,
    run_ids: Mapping[date, UUID],
    execution_orders: Mapping[date, Sequence[str]],
    max_days: int,
    max_recordings: int,
    max_file_bytes: int,
) -> ReplayTimelineResult:
    """Load one closed corpus and replay its uncommitted chronological suffix."""

    _bounded_limit(max_days, field="max_days", maximum=_MAX_COLLECTION_SIZE)
    _bounded_limit(
        max_recordings,
        field="max_recordings",
        maximum=_MAX_COLLECTION_SIZE,
    )
    _positive_limit(max_file_bytes, field="max_file_bytes")

    corpus, manifest_identity = _load_corpus(
        root=corpus_root,
        relative_path=corpus_path,
        max_days=max_days,
        max_file_bytes=max_file_bytes,
    )
    _validate_attempt_inputs(corpus=corpus, run_ids=run_ids)
    recordings = _load_recording_set(
        root=recordings_root,
        expected_identity=manifest_identity,
        max_recordings=max_recordings,
        max_file_bytes=max_file_bytes,
    )
    checkpoints = _FileTimelineCheckpointStore(
        root=checkpoints_root,
        corpus=corpus,
        recording_manifest_identity=manifest_identity,
        max_file_bytes=max_file_bytes,
    )
    _validate_result_identities(
        corpus=corpus,
        run_ids=run_ids,
        checkpoints=checkpoints,
    )
    return ReplayTimelineRunner(
        day_runner=ReplayOnlyRunner(recordings=recordings),
        checkpoints=checkpoints,
    ).run(
        corpus,
        run_ids=run_ids,
        execution_orders=execution_orders,
    )


def _load_corpus(
    *,
    root: Path,
    relative_path: str,
    max_days: int,
    max_file_bytes: int,
) -> tuple[DatedReplayCorpus, str]:
    _require_exact_file_tree(root=root, relative_path=relative_path)
    descriptor = _json_mapping(
        read_bounded_regular_file(
            root=root,
            relative_path=relative_path,
            max_file_bytes=max_file_bytes,
        ),
        field="replay corpus descriptor",
    )
    if frozenset(descriptor) != _DESCRIPTOR_KEYS:
        raise ValueError("the replay corpus descriptor must be a closed object")
    if descriptor["schema_version"] != "1.0.0":
        raise ValueError("the replay corpus descriptor schema version is unsupported")

    raw_days = _array(descriptor["days"], field="replay corpus days")
    day_count = _integer(descriptor["day_count"], field="day_count")
    if day_count != len(raw_days):
        raise ValueError("day_count does not match replay corpus days")
    if not 1 <= day_count <= max_days:
        raise ValueError("the replay corpus exceeds the authorized day bound")

    parsed_days: list[tuple[date, UUID, Mapping[str, object]]] = []
    for index, raw_day in enumerate(raw_days):
        day = _mapping(raw_day, field=f"days[{index}]")
        if frozenset(day) != _DAY_KEYS:
            raise ValueError("every replay corpus day must be a closed object")
        parsed_days.append(
            (
                _iso_date(day["simulated_date"], field=f"days[{index}].simulated_date"),
                _uuid(day["capture_run_id"], field=f"days[{index}].capture_run_id"),
                _mapping(day["run_input"], field=f"days[{index}].run_input"),
            )
        )

    parsed_days.sort(key=lambda item: item[0])
    dates = tuple(item[0] for item in parsed_days)
    _require_consecutive_dates(dates)
    if _iso_date(descriptor["start_date"], field="start_date") != dates[0]:
        raise ValueError("start_date does not match the first corpus day")
    if _iso_date(descriptor["end_date"], field="end_date") != dates[-1]:
        raise ValueError("end_date does not match the last corpus day")

    capture_run_ids = {simulated_date: run_id for simulated_date, run_id, _ in parsed_days}
    if len(capture_run_ids) != len(parsed_days):
        raise ValueError("replay corpus dates must be unique")
    if len(set(capture_run_ids.values())) != len(capture_run_ids):
        raise ValueError("capture run identities must be distinct")

    corpus_id = _uuid(descriptor["corpus_id"], field="corpus_id")
    captured_at = _utc_timestamp(descriptor["captured_at"], field="captured_at")
    corpus = DatedReplayCorpus.capture(
        corpus_id=corpus_id,
        captured_at=captured_at,
        daily_run_inputs=tuple(run_input for _, _, run_input in parsed_days),
        capture_run_ids=capture_run_ids,
    )
    declared_corpus_identity = _sha256_identity(
        descriptor["corpus_digest"],
        field="corpus_digest",
    )
    if corpus.corpus_digest != declared_corpus_identity:
        raise ValueError("corpus_digest does not match the canonical dated corpus")

    manifest_identity = _sha256_identity(
        descriptor["recording_manifest_sha256"],
        field="recording_manifest_sha256",
    )
    return corpus, manifest_identity


def _load_recording_set(
    *,
    root: Path,
    expected_identity: str,
    max_recordings: int,
    max_file_bytes: int,
) -> ExactRecordingSet:
    raw_manifest = read_bounded_regular_file(
        root=root,
        relative_path=_MANIFEST_NAME,
        max_file_bytes=max_file_bytes,
    )
    manifest = _json_mapping(raw_manifest, field="recording manifest")
    if frozenset(manifest) != _MANIFEST_KEYS:
        raise ValueError("the recording manifest must be a closed object")
    if manifest["schema_version"] != "1.0.0":
        raise ValueError("the recording manifest schema version is unsupported")

    raw_entries = _array(manifest["recordings"], field="recordings")
    if len(raw_entries) > max_recordings:
        raise ValueError("the recording manifest exceeds the authorized recording bound")
    normalized_entries: list[dict[str, object]] = []
    request_hashes: list[str] = []
    seen: set[str] = set()
    for index, raw_entry in enumerate(raw_entries):
        entry = _mapping(raw_entry, field=f"recordings[{index}]")
        if frozenset(entry) != _MANIFEST_ENTRY_KEYS:
            raise ValueError("every recording manifest entry must be a closed object")
        request_hash = _sha256_identity(
            entry["request_hash"],
            field=f"recordings[{index}].request_hash",
        )
        response_sha256 = _hex_digest(
            entry["response_sha256"],
            field=f"recordings[{index}].response_sha256",
        )
        if request_hash in seen:
            raise ValueError("recording request hashes must be unique")
        seen.add(request_hash)
        request_hashes.append(request_hash)
        normalized_entries.append(
            {
                "request_hash": request_hash,
                "response_sha256": response_sha256,
            }
        )

    normalized_entries.sort(key=lambda entry: cast(str, entry["request_hash"]))
    normalized_manifest = {
        "schema_version": "1.0.0",
        "recordings": normalized_entries,
    }
    if _digest(_canonical(normalized_manifest)) != expected_identity:
        raise ValueError("recording_manifest_sha256 does not match the canonical manifest")

    raw_manifest_identity = hashlib.sha256(_canonical(manifest)).hexdigest()
    return load_exact_recordings(
        root=root,
        expected_set_digest=raw_manifest_identity,
        expected_request_hashes=tuple(request_hashes),
        max_file_bytes=max_file_bytes,
    )


def _validate_attempt_inputs(
    *,
    corpus: DatedReplayCorpus,
    run_ids: Mapping[date, UUID],
) -> None:
    dates = frozenset(day.simulated_date for day in corpus.days)
    if frozenset(run_ids) != dates:
        raise ValueError("run_ids must name every corpus date exactly once")
    values = tuple(run_ids.values())
    if any(not isinstance(run_id, UUID) for run_id in values):
        raise TypeError("run_ids values must be UUIDs")
    if len(set(values)) != len(values):
        raise ValueError("replay run identities must be distinct")
    capture_ids = frozenset(day.capture_run_id for day in corpus.days)
    if any(run_id in capture_ids for run_id in values):
        raise ValueError("replay and capture run identities must be distinct")


def _validate_result_identities(
    *,
    corpus: DatedReplayCorpus,
    run_ids: Mapping[date, UUID],
    checkpoints: _FileTimelineCheckpointStore,
) -> None:
    final_ids: list[UUID] = []
    for day in corpus.days:
        completed = checkpoints.get_completed(corpus.corpus_digest, day.simulated_date)
        final_ids.append(
            completed.envelope.run_id if completed is not None else run_ids[day.simulated_date]
        )
    if len(final_ids) != len(set(final_ids)):
        raise ValueError("the resumed timeline would contain duplicate run identities")


class _FileTimelineCheckpointStore:
    """A closed, immutable file store for atomically published completed days."""

    __slots__ = (
        "_capture_ids",
        "_corpus_digest",
        "_filenames",
        "_manifest_identity",
        "_max_file_bytes",
        "_root",
    )

    def __init__(
        self,
        *,
        root: Path,
        corpus: DatedReplayCorpus,
        recording_manifest_identity: str,
        max_file_bytes: int,
    ) -> None:
        self._root = root
        self._corpus_digest = corpus.corpus_digest
        self._manifest_identity = recording_manifest_identity
        self._max_file_bytes = max_file_bytes
        self._capture_ids = {day.simulated_date: day.capture_run_id for day in corpus.days}
        self._filenames = {
            day.simulated_date: _checkpoint_name(day.simulated_date) for day in corpus.days
        }
        self._validate_root()

    def get_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
    ) -> ReplayResult | None:
        self._validate_lookup(corpus_digest, simulated_date)
        filename = self._filenames[simulated_date]
        with _directory_fd(self._root) as root_fd:
            if filename not in os.listdir(root_fd):
                return None
        raw = read_bounded_regular_file(
            root=self._root,
            relative_path=filename,
            max_file_bytes=self._max_file_bytes,
        )
        return self._decode_checkpoint(raw, simulated_date=simulated_date)

    def commit_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
        result: ReplayResult,
    ) -> None:
        self._validate_lookup(corpus_digest, simulated_date)
        self._validate_result(result, simulated_date=simulated_date)
        payload = self._encode_checkpoint(result, simulated_date=simulated_date)
        if len(payload) > self._max_file_bytes:
            raise ValueError("the completed-day checkpoint exceeds the authorized file bound")
        self._publish_immutable(self._filenames[simulated_date], payload)

    def _validate_root(self) -> None:
        allowed = frozenset(self._filenames.values())
        with _directory_fd(self._root) as root_fd:
            entries = frozenset(os.listdir(root_fd))
        unexpected = entries - allowed
        if unexpected:
            raise ValueError("the checkpoint directory contains unrecognized entries")
        for filename in entries:
            raw = read_bounded_regular_file(
                root=self._root,
                relative_path=filename,
                max_file_bytes=self._max_file_bytes,
            )
            simulated_date = next(
                value for value, candidate in self._filenames.items() if candidate == filename
            )
            self._decode_checkpoint(raw, simulated_date=simulated_date)

    def _validate_lookup(self, corpus_digest: str, simulated_date: date) -> None:
        if corpus_digest != self._corpus_digest:
            raise ValueError("checkpoint lookup used a different corpus identity")
        if simulated_date not in self._filenames:
            raise ValueError("checkpoint lookup used a date outside the corpus")

    def _validate_result(self, result: ReplayResult, *, simulated_date: date) -> None:
        if result.envelope.status != "completed":
            raise ValueError("only completed replay days may be checkpointed")
        if result.envelope.mode != "replay":
            raise ValueError("only replay envelopes may be checkpointed")
        if result.envelope.replay_of != self._capture_ids[simulated_date]:
            raise ValueError("checkpoint replay identity does not match the captured day")
        if result.envelope.run_id == result.envelope.replay_of:
            raise ValueError("checkpoint run identity must differ from its capture identity")
        if result.envelope.semantic_digest != result.semantic_digest:
            raise ValueError("checkpoint envelope and semantic digest disagree")
        if _digest(result.semantic_bytes) != result.semantic_digest:
            raise ValueError("checkpoint semantic bytes do not match their digest")
        if result.semantic_bytes != _canonical(result.semantic_artifact):
            raise ValueError("checkpoint semantic bytes are not canonical")
        _validate_checkpoint_artifact(
            result.semantic_artifact,
            simulated_date=simulated_date,
            request_hashes=result.request_hashes,
        )

    def _encode_checkpoint(
        self,
        result: ReplayResult,
        *,
        simulated_date: date,
    ) -> bytes:
        projection: dict[str, object] = {
            "schema_version": "1.0.0",
            "corpus_digest": self._corpus_digest,
            "recording_manifest_sha256": self._manifest_identity,
            "simulated_date": simulated_date.isoformat(),
            "envelope": {
                "run_id": str(result.envelope.run_id),
                "mode": result.envelope.mode,
                "replay_of": str(result.envelope.replay_of),
                "status": result.envelope.status,
                "semantic_digest": result.envelope.semantic_digest,
            },
            "semantic_artifact": deepcopy(dict(result.semantic_artifact)),
            "request_hashes": list(result.request_hashes),
        }
        value = {**projection, "checkpoint_digest": _digest(_canonical(projection))}
        return _canonical(value)

    def _decode_checkpoint(
        self,
        raw: bytes,
        *,
        simulated_date: date,
    ) -> ReplayResult:
        checkpoint = _json_mapping(raw, field="completed-day checkpoint")
        if frozenset(checkpoint) != _CHECKPOINT_KEYS:
            raise ValueError("a completed-day checkpoint must be a closed object")
        if checkpoint["schema_version"] != "1.0.0":
            raise ValueError("the completed-day checkpoint schema version is unsupported")
        projection = {
            key: deepcopy(value) for key, value in checkpoint.items() if key != "checkpoint_digest"
        }
        declared_checkpoint_identity = _sha256_identity(
            checkpoint["checkpoint_digest"],
            field="checkpoint_digest",
        )
        if _digest(_canonical(projection)) != declared_checkpoint_identity:
            raise ValueError("completed-day checkpoint integrity verification failed")
        if checkpoint["corpus_digest"] != self._corpus_digest:
            raise ValueError("completed-day checkpoint belongs to another corpus")
        if checkpoint["recording_manifest_sha256"] != self._manifest_identity:
            raise ValueError("completed-day checkpoint belongs to another recording set")
        if checkpoint["simulated_date"] != simulated_date.isoformat():
            raise ValueError("completed-day checkpoint belongs to another date")

        envelope_value = _mapping(checkpoint["envelope"], field="checkpoint.envelope")
        if frozenset(envelope_value) != _ENVELOPE_KEYS:
            raise ValueError("checkpoint envelope must be a closed object")
        run_id = _uuid(envelope_value["run_id"], field="checkpoint.envelope.run_id")
        replay_of = _uuid(
            envelope_value["replay_of"],
            field="checkpoint.envelope.replay_of",
        )
        if envelope_value["mode"] != "replay" or envelope_value["status"] != "completed":
            raise ValueError("checkpoint envelope must be a completed replay")
        semantic_digest = _sha256_identity(
            envelope_value["semantic_digest"],
            field="checkpoint.envelope.semantic_digest",
        )
        artifact = _mapping(
            checkpoint["semantic_artifact"],
            field="checkpoint.semantic_artifact",
        )
        semantic_bytes = _canonical(artifact)
        if _digest(semantic_bytes) != semantic_digest:
            raise ValueError("checkpoint semantic artifact does not match its digest")
        request_hashes = tuple(
            _sha256_identity(value, field="checkpoint.request_hashes")
            for value in _array(
                checkpoint["request_hashes"],
                field="checkpoint.request_hashes",
            )
        )
        if request_hashes != tuple(sorted(set(request_hashes))):
            raise ValueError("checkpoint request hashes must be unique and ordered")

        result = ReplayResult(
            envelope=RunEnvelope(
                run_id=run_id,
                mode="replay",
                replay_of=replay_of,
                status="completed",
                semantic_digest=semantic_digest,
            ),
            semantic_artifact=deepcopy(dict(artifact)),
            semantic_bytes=semantic_bytes,
            semantic_digest=semantic_digest,
            request_hashes=request_hashes,
        )
        self._validate_result(result, simulated_date=simulated_date)
        return result

    def _publish_immutable(self, filename: str, payload: bytes) -> None:
        temporary_name = f".{filename}.{uuid4().hex}.tmp"
        with _directory_fd(self._root) as root_fd:
            entries = frozenset(os.listdir(root_fd))
            unexpected = entries - frozenset(self._filenames.values())
            if unexpected:
                raise ValueError("the checkpoint directory contains unrecognized entries")
            file_fd = os.open(
                temporary_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o600,
                dir_fd=root_fd,
            )
            try:
                _write_all(file_fd, payload)
                os.fsync(file_fd)
            finally:
                os.close(file_fd)

            published = False
            try:
                os.link(
                    temporary_name,
                    filename,
                    src_dir_fd=root_fd,
                    dst_dir_fd=root_fd,
                    follow_symlinks=False,
                )
                published = True
                os.fsync(root_fd)
            except FileExistsError:
                existing = read_bounded_regular_file(
                    root=self._root,
                    relative_path=filename,
                    max_file_bytes=self._max_file_bytes,
                )
                if existing != payload:
                    raise RuntimeError("an immutable completed-day checkpoint already exists")
            finally:
                try:
                    os.unlink(temporary_name, dir_fd=root_fd)
                except FileNotFoundError:
                    pass
                if published:
                    os.fsync(root_fd)


def _validate_checkpoint_artifact(
    artifact: Mapping[str, object],
    *,
    simulated_date: date,
    request_hashes: tuple[str, ...],
) -> None:
    if artifact.get("status") != "completed":
        raise ValueError("checkpoint semantic artifact must be completed")
    typed_input = _mapping(
        artifact.get("typed_input"),
        field="checkpoint.semantic_artifact.typed_input",
    )
    if typed_input.get("simulated_date") != simulated_date.isoformat():
        raise ValueError("checkpoint semantic artifact belongs to another date")
    artifact_hashes = _array(
        artifact.get("request_hashes"),
        field="checkpoint.semantic_artifact.request_hashes",
    )
    if tuple(artifact_hashes) != request_hashes:
        raise ValueError("checkpoint request hash projections disagree")


def _require_exact_file_tree(*, root: Path, relative_path: str) -> None:
    parts = _relative_parts(relative_path)
    with _directory_fd(root) as root_fd:
        directory_fd = os.dup(root_fd)
        try:
            for index, part in enumerate(parts):
                if frozenset(os.listdir(directory_fd)) != {part}:
                    raise ValueError("the corpus directory contains undeclared entries")
                if index == len(parts) - 1:
                    break
                next_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
                    dir_fd=directory_fd,
                )
                os.close(directory_fd)
                directory_fd = next_fd
        finally:
            os.close(directory_fd)


@contextmanager
def _directory_fd(root: Path) -> Iterator[int]:
    descriptor = os.open(
        root,
        os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
    )
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISDIR(metadata.st_mode):
            raise ValueError("an authorized artifact root must be a directory")
        yield descriptor
    finally:
        os.close(descriptor)


def _relative_parts(relative_path: str) -> tuple[str, ...]:
    if not isinstance(relative_path, str) or not relative_path:
        raise ValueError("corpus_path must be a non-empty relative path")
    if relative_path.startswith("/"):
        raise ValueError("corpus_path must be relative to corpus_root")
    parts = tuple(relative_path.split("/"))
    if any(part in {"", ".", ".."} or "\x00" in part for part in parts):
        raise ValueError("corpus_path may not traverse corpus_root")
    return parts


def _require_consecutive_dates(dates: tuple[date, ...]) -> None:
    if len(set(dates)) != len(dates):
        raise ValueError("replay corpus dates must be unique")
    if any(current != dates[0] + timedelta(days=offset) for offset, current in enumerate(dates)):
        raise ValueError("replay corpus dates must be consecutive")


def _json_mapping(value: bytes, *, field: str) -> Mapping[str, object]:
    try:
        decoded = json.loads(value, object_pairs_hook=_closed_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{field} must be duplicate-free UTF-8 JSON") from error
    return _mapping(decoded, field=field)


def _closed_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _mapping(value: object, *, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    return cast(Mapping[str, object], value)


def _array(value: object, *, field: str) -> list[object]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array")
    return cast(list[object], value)


def _integer(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    return value


def _bounded_limit(value: int, *, field: str, maximum: int) -> None:
    parsed = _integer(value, field=field)
    if not 1 <= parsed <= maximum:
        raise ValueError(f"{field} must be between 1 and {maximum}")


def _positive_limit(value: int, *, field: str) -> None:
    parsed = _integer(value, field=field)
    if parsed < 1:
        raise ValueError(f"{field} must be a positive integer")


def _iso_date(value: object, *, field: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO date") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{field} must be a canonical ISO date")
    return parsed


def _utc_timestamp(value: object, *, field: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError(f"{field} must be an explicit UTC timestamp")
    try:
        parsed = datetime.fromisoformat(f"{value[:-1]}+00:00")
    except ValueError as error:
        raise ValueError(f"{field} must be a valid UTC timestamp") from error
    return parsed.astimezone(UTC)


def _uuid(value: object, *, field: str) -> UUID:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a UUID string")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError(f"{field} must be a UUID string") from error
    if str(parsed) != value:
        raise ValueError(f"{field} must be a canonical UUID string")
    return parsed


def _sha256_identity(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.startswith(_SHA256_PREFIX):
        raise ValueError(f"{field} must use the sha256 identity scheme")
    _hex_digest(value.removeprefix(_SHA256_PREFIX), field=field)
    return value


def _hex_digest(value: object, *, field: str) -> str:
    if not isinstance(value, str) or len(value) != _HEX_DIGEST_LENGTH:
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    if any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _checkpoint_name(simulated_date: date) -> str:
    return f"completed-{simulated_date.isoformat()}.json"


def _canonical(value: object) -> bytes:
    public = import_module("nodetrust_orchestration")
    canonicalize = cast(Callable[[object], object], getattr(public, "canonicalize_rfc8785"))
    result = canonicalize(cast(JsonValue, value))
    if not isinstance(result, bytes):
        raise ValueError("the RFC 8785 canonicalizer did not return bytes")
    return result


def _digest(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


def _write_all(file_fd: int, payload: bytes) -> None:
    view = memoryview(payload)
    written = 0
    while written < len(view):
        try:
            count = os.write(file_fd, view[written:])
        except OSError as error:
            if error.errno == errno.EINTR:
                continue
            raise
        if count == 0:
            raise OSError("checkpoint write made no progress")
        written += count


__all__ = ["invoke_file_timeline"]
