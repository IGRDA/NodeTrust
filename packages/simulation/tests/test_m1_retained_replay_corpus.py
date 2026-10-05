"""Repository-retained MIL-1 replay corpus contract for T424 and INV-080.

The retained bundle is an executable input, not a package-local convenience fixture.  It
must close over the exact scenario, invocation descriptor, requests, recorded responses,
and selected RunConfig while keeping synthetic labels outside the Producer-visible replay.
"""

from __future__ import annotations

import json
import shutil
import socket
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, Literal, NoReturn, Protocol, cast
from uuid import UUID

import pytest
import rfc8785

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]
type _JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCENARIO_ID = "10000000-0000-4000-8000-000000000032"
CONFIG_RELATIVE_PATH = Path("experiments/configs/m1-synthetic.json")
SCENARIO_RELATIVE_PATH = Path(f"experiments/scenarios/{SCENARIO_ID}.json")
DESCRIPTOR_RELATIVE_PATH = Path(f"experiments/scenarios/{SCENARIO_ID}.replay.json")
CONTENT_MANIFEST_RELATIVE_PATH = Path(f"experiments/scenarios/{SCENARIO_ID}.manifest.json")
RECORDING_DIRECTORY_RELATIVE_PATH = Path(f"experiments/recordings/{SCENARIO_ID}")
RECORDING_MANIFEST_RELATIVE_PATH = RECORDING_DIRECTORY_RELATIVE_PATH / "manifest.json"

RUN_CONFIG_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/run_config.schema.json"
MODEL_ASSIGNMENT_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/model_assignment.schema.json"
WORLD_CLOCK_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/world_clock.schema.json"
SIM_SCENARIO_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/sim_scenario.schema.json"
DOCUMENT_VERSION_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/document_version.schema.json"
EVIDENCE_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/evidence.schema.json"

MAX_FILE_BYTES = 1024 * 1024
REPLAY_RUN_ID = UUID("10000000-0000-4000-8000-000000000034")
SHA256_PREFIX = "sha256:"
FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "api_key",
        "authorization",
        "bearer",
        "credential",
        "password",
        "secret",
        "token",
    }
)
FORBIDDEN_PRODUCER_LABEL_KEYS = frozenset(
    {
        "expected_answer",
        "expected_changes",
        "expected_facts",
        "expected_label_source",
        "expected_labels",
        "gold_facts",
        "gold_labels",
        "linked_answers",
        "resolved_entities",
    }
)


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _RunEnvelope(Protocol):
    @property
    def mode(self) -> Literal["replay"]: ...

    @property
    def replay_of(self) -> UUID: ...

    @property
    def status(self) -> Literal["completed", "incomplete"]: ...


class _ReplayResult(Protocol):
    @property
    def envelope(self) -> _RunEnvelope: ...

    @property
    def semantic_artifact(self) -> Mapping[str, object]: ...

    @property
    def semantic_bytes(self) -> bytes: ...

    @property
    def semantic_digest(self) -> str: ...

    @property
    def request_hashes(self) -> tuple[str, ...]: ...


class _FileReplayInvocation(Protocol):
    def __call__(
        self,
        run_input: Mapping[str, object],
        *,
        config_root: Path,
        config_path: str,
        scenario_root: Path,
        scenario_path: str,
        recordings_root: Path,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
        max_file_bytes: int,
    ) -> _ReplayResult: ...


class _DuplicateKey(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class _CorpusPaths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / CONFIG_RELATIVE_PATH

    @property
    def scenario(self) -> Path:
        return self.root / SCENARIO_RELATIVE_PATH

    @property
    def descriptor(self) -> Path:
        return self.root / DESCRIPTOR_RELATIVE_PATH

    @property
    def content_manifest(self) -> Path:
        return self.root / CONTENT_MANIFEST_RELATIVE_PATH

    @property
    def recording_directory(self) -> Path:
        return self.root / RECORDING_DIRECTORY_RELATIVE_PATH

    @property
    def recording_manifest(self) -> Path:
        return self.root / RECORDING_MANIFEST_RELATIVE_PATH

    @property
    def anchors(self) -> tuple[Path, ...]:
        return (
            self.config,
            self.scenario,
            self.descriptor,
            self.content_manifest,
            self.recording_manifest,
        )


@dataclass(frozen=True, slots=True)
class _Artifacts:
    paths: _CorpusPaths
    config: _JsonObject
    scenario: _JsonObject
    descriptor: _JsonObject
    content_manifest: _JsonObject
    recording_manifest: _JsonObject


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey(f"duplicate key {key!r}")
        result[key] = value
    return result


def _load_json(path: Path) -> object:
    try:
        return json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, _DuplicateKey) as error:
        raise AssertionError(f"{path} must be strict readable JSON: {error}") from error


def _object(value: object, label: str) -> _JsonObject:
    assert isinstance(value, dict), f"{label} must be a JSON object"
    return cast(_JsonObject, value)


def _array(value: object, label: str) -> list[Any]:
    assert isinstance(value, list), f"{label} must be a JSON array"
    return value


def _string(value: object, label: str) -> str:
    assert isinstance(value, str) and value.strip(), f"{label} must be a nonblank string"
    return value


def _integer(value: object, label: str) -> int:
    assert isinstance(value, int) and not isinstance(value, bool) and value >= 0, (
        f"{label} must be a non-negative integer"
    )
    return value


def _uuid(value: object, label: str) -> UUID:
    raw = _string(value, label)
    try:
        parsed = UUID(raw)
    except ValueError as error:
        raise AssertionError(f"{label} must be a UUID") from error
    assert str(parsed) == raw, f"{label} must use canonical UUID text"
    return parsed


def _timestamp(value: object, label: str) -> datetime:
    raw = _string(value, label)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise AssertionError(f"{label} must be an RFC 3339 timestamp") from error
    assert parsed.tzinfo is not None, f"{label} must be timezone-aware"
    return parsed


def _exact_keys(value: Mapping[str, object], expected: set[str], label: str) -> None:
    assert set(value) == expected, (
        f"{label} fields differ: missing={sorted(expected - set(value))!r}, "
        f"unexpected={sorted(set(value) - expected)!r}"
    )


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _raw_digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _artifact_digest(value: object) -> str:
    return f"{SHA256_PREFIX}{_raw_digest(_canonical_bytes(value))}"


def _write_canonical_json(path: Path, value: object) -> None:
    path.write_bytes(_canonical_bytes(value))


def _schema(path: Path) -> _JsonObject:
    return _object(_load_json(path), path.name)


def _schema_validator(
    schema: _JsonObject,
    *,
    resources: Sequence[_JsonObject] = (),
) -> _SchemaValidator:
    jsonschema_module = import_module("jsonschema")
    referencing_module = import_module("referencing")
    validator_class = getattr(jsonschema_module, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(validator_class, "check_schema"))
    validator_factory = cast(Callable[..., object], validator_class)
    format_checker_factory = cast(Callable[[], object], getattr(jsonschema_module, "FormatChecker"))
    registry_factory = cast(Callable[[], object], getattr(referencing_module, "Registry"))
    resource_class = getattr(referencing_module, "Resource")
    resource_from_contents = cast(
        Callable[[object], object], getattr(resource_class, "from_contents")
    )

    check_schema(schema)
    registry = registry_factory()
    with_resources = cast(
        Callable[[Iterable[tuple[str, object]]], object],
        getattr(registry, "with_resources"),
    )
    registered: list[tuple[str, object]] = []
    for resource in resources:
        check_schema(resource)
        registered.append(
            (
                _string(resource.get("$id"), "registered schema $id"),
                resource_from_contents(resource),
            )
        )
    registry = with_resources(registered)
    return cast(
        _SchemaValidator,
        validator_factory(
            schema,
            registry=registry,
            format_checker=format_checker_factory(),
        ),
    )


def _schema_errors(validator: _SchemaValidator, instance: object) -> tuple[str, ...]:
    return tuple(
        sorted(
            f"/{'/'.join(str(part) for part in error.absolute_path)} "
            f"[{error.validator}]: {error.message}"
            for error in validator.iter_errors(instance)
        )
    )


def _load_artifacts(root: Path) -> _Artifacts:
    paths = _CorpusPaths(root)
    return _Artifacts(
        paths=paths,
        config=_object(_load_json(paths.config), "m1-synthetic.json"),
        scenario=_object(_load_json(paths.scenario), paths.scenario.name),
        descriptor=_object(_load_json(paths.descriptor), paths.descriptor.name),
        content_manifest=_object(
            _load_json(paths.content_manifest), paths.content_manifest.name
        ),
        recording_manifest=_object(
            _load_json(paths.recording_manifest), paths.recording_manifest.name
        ),
    )


def _missing_anchors(paths: _CorpusPaths) -> tuple[Path, ...]:
    return tuple(path for path in paths.anchors if not path.is_file() or path.is_symlink())


@pytest.fixture(scope="module")
def retained_corpus() -> _Artifacts:
    paths = _CorpusPaths(REPOSITORY_ROOT)
    if _missing_anchors(paths):
        pytest.skip("the dedicated T424 presence test owns the intentional retained-corpus red")
    return _load_artifacts(REPOSITORY_ROOT)


def _iter_named_values(
    value: object,
    path: tuple[str, ...] = (),
) -> Iterable[tuple[tuple[str, ...], str, object]]:
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            key = str(raw_key)
            yield (*path, key), key, child
            yield from _iter_named_values(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _iter_named_values(child, (*path, str(index)))


def _config_projection(config: _JsonObject, schema: _JsonObject) -> _JsonObject:
    contract = _object(schema.get("x-nodetrust-config-hash"), "config hash contract")
    pointers = _array(contract.get("projection"), "config hash projection")
    projection: _JsonObject = {}
    for index, value in enumerate(pointers):
        pointer = _string(value, f"config hash projection[{index}]")
        parts = pointer.removeprefix("/").split("/")
        assert pointer.startswith("/") and len(parts) == 1, (
            f"T424 expects the accepted top-level RunConfig projection, got {pointer!r}"
        )
        projection[parts[0]] = config[parts[0]]
    return projection


def _run_input(retained: _Artifacts) -> _JsonObject:
    return _object(retained.descriptor.get("run_input"), "descriptor.run_input")


def _requests_by_hash(retained: _Artifacts) -> dict[str, _JsonObject]:
    run_input = _run_input(retained)
    result: dict[str, _JsonObject] = {}
    for index, raw_request in enumerate(
        _array(run_input.get("requests"), "descriptor.run_input.requests")
    ):
        request = _object(raw_request, f"descriptor.run_input.requests[{index}]")
        request_hash = _artifact_digest(request)
        assert request_hash not in result, f"duplicate exact request identity {request_hash}"
        result[request_hash] = request
    return result


def _manifest_entries(manifest: Mapping[str, object]) -> list[_JsonObject]:
    return [
        _object(value, f"recordings[{index}]")
        for index, value in enumerate(_array(manifest.get("recordings"), "recordings"))
    ]


def _response_paths(retained: _Artifacts) -> tuple[Path, ...]:
    return tuple(
        retained.paths.recording_directory
        / _string(entry.get("request_hash"), "recording.request_hash").removeprefix(
            SHA256_PREFIX
        )
        for entry in _manifest_entries(retained.recording_manifest)
    )


def _responses(retained: _Artifacts) -> dict[str, _JsonObject]:
    requests = _requests_by_hash(retained)
    entries = _manifest_entries(retained.recording_manifest)
    manifest_hashes = [
        _string(entry.get("request_hash"), "recording.request_hash") for entry in entries
    ]
    assert manifest_hashes == sorted(manifest_hashes), (
        "recording entries must use stable request-hash order"
    )
    assert len(manifest_hashes) == len(set(manifest_hashes))
    assert set(manifest_hashes) == set(requests), (
        "the recording manifest must cover every exact request and no invented request"
    )

    responses: dict[str, _JsonObject] = {}
    for index, (entry, response_path) in enumerate(
        zip(entries, _response_paths(retained), strict=True)
    ):
        _exact_keys(entry, {"request_hash", "response_sha256"}, f"recordings[{index}]")
        assert response_path.is_file() and not response_path.is_symlink(), (
            f"missing immutable recording {response_path}"
        )
        response_bytes = response_path.read_bytes()
        assert entry.get("response_sha256") == _raw_digest(response_bytes), (
            f"recording bytes do not match manifest identity {response_path.name}"
        )
        response = _object(_load_json(response_path), response_path.name)
        assert response_bytes == _canonical_bytes(response), (
            f"{response_path.name} must retain exact RFC 8785 JSON bytes"
        )
        request_hash = _string(entry.get("request_hash"), "recording.request_hash")
        assert response.get("request_id") == requests[request_hash].get("request_id")
        responses[request_hash] = response
    return responses


def _recorded_evidence_closure(retained: _Artifacts) -> None:
    document_validator = _schema_validator(_schema(DOCUMENT_VERSION_SCHEMA_PATH))
    evidence_validator = _schema_validator(_schema(EVIDENCE_SCHEMA_PATH))
    documents: dict[str, _JsonObject] = {}
    contents: dict[str, str] = {}
    evidence_spans: dict[str, _JsonObject] = {}
    accepted_fact_changes: list[_JsonObject] = []
    as_of = _timestamp(
        _object(retained.scenario.get("world_clock"), "scenario.world_clock").get("as_of"),
        "scenario.world_clock.as_of",
    )

    for response in _responses(retained).values():
        typed_outputs = _object(response.get("typed_outputs"), "response.typed_outputs")
        for index, raw_document in enumerate(
            _array(typed_outputs.get("documents", []), "typed_outputs.documents")
        ):
            document = _object(raw_document, f"typed_outputs.documents[{index}]")
            errors = _schema_errors(document_validator, document)
            assert not errors, "recorded DocumentVersion is invalid:\n" + "\n".join(errors)
            document_id = str(
                _uuid(document.get("document_version_id"), "document.document_version_id")
            )
            assert document_id not in documents or documents[document_id] == document, (
                f"immutable document version {document_id} changed between responses"
            )
            published_at = document.get("published_at")
            if published_at is not None:
                assert _timestamp(published_at, "document.published_at") <= as_of
            assert _timestamp(document.get("fetched_at"), "document.fetched_at") <= as_of
            documents[document_id] = document

        for index, raw_content in enumerate(
            _array(typed_outputs.get("retained_documents", []), "typed_outputs.retained_documents")
        ):
            retained_content = _object(
                raw_content, f"typed_outputs.retained_documents[{index}]"
            )
            _exact_keys(
                retained_content,
                {"document_version_id", "content_utf8"},
                f"typed_outputs.retained_documents[{index}]",
            )
            document_id = str(
                _uuid(
                    retained_content.get("document_version_id"),
                    "retained_document.document_version_id",
                )
            )
            text = _string(
                retained_content.get("content_utf8"), "retained_document.content_utf8"
            )
            assert text.isascii(), "MIL-1 byte and character evidence offsets must coincide"
            assert document_id not in contents or contents[document_id] == text, (
                f"retained document bytes changed for {document_id}"
            )
            contents[document_id] = text

        for index, raw_evidence in enumerate(
            _array(typed_outputs.get("evidence_spans", []), "typed_outputs.evidence_spans")
        ):
            evidence = _object(raw_evidence, f"typed_outputs.evidence_spans[{index}]")
            errors = _schema_errors(evidence_validator, evidence)
            assert not errors, "recorded EvidenceSpan is invalid:\n" + "\n".join(errors)
            evidence_id = str(_uuid(evidence.get("evidence_id"), "evidence.evidence_id"))
            assert evidence_id not in evidence_spans or evidence_spans[evidence_id] == evidence
            evidence_spans[evidence_id] = evidence

        accepted_fact_changes.extend(
            _object(value, f"accepted_fact_changes[{index}]")
            for index, value in enumerate(
                _array(
                    typed_outputs.get("accepted_fact_changes", []),
                    "typed_outputs.accepted_fact_changes",
                )
            )
        )

    snapshot = _object(retained.scenario.get("source_snapshot"), "scenario.source_snapshot")
    snapshot_document_ids = {
        str(_uuid(value, "source_snapshot.document_version_id"))
        for value in _array(
            snapshot.get("document_version_ids"), "source_snapshot.document_version_ids"
        )
    }
    assert snapshot_document_ids == set(documents) == set(contents), (
        "the source snapshot, DocumentVersions, and retained bytes must close over one exact set"
    )
    assert evidence_spans, "the retained MIL-1 day must exercise evidence-backed knowledge"
    for evidence in evidence_spans.values():
        document_id = _string(evidence.get("document_version_id"), "evidence.document_version_id")
        assert document_id in contents
        content_text = contents[document_id]
        content_bytes = content_text.encode("utf-8")
        document = documents[document_id]
        assert document.get("content_digest") == f"{SHA256_PREFIX}{_raw_digest(content_bytes)}"
        assert document.get("blob_ref") == (
            f"blob:{SHA256_PREFIX}{_raw_digest(content_bytes)}"
        )
        assert document.get("byte_size") == len(content_bytes)
        start = _integer(evidence.get("start_offset"), "evidence.start_offset")
        end = _integer(evidence.get("end_offset"), "evidence.end_offset")
        assert start < end <= len(content_text)
        quote = _string(evidence.get("quoted_text"), "evidence.quoted_text")
        assert quote == content_text[start:end]
        assert quote.encode("utf-8") == content_bytes[start:end], (
            "evidence must address the exact retained half-open byte span"
        )
        entailment = _object(evidence.get("entailment"), "evidence.entailment")
        assert entailment.get("verdict") == "entailed"

    assert accepted_fact_changes, "the executable MIL-1 day must produce an accepted fact change"
    for index, change in enumerate(accepted_fact_changes):
        evidence_ids = {
            _string(value, f"accepted_fact_changes[{index}].evidence_id")
            for value in _array(
                change.get("evidence_ids"),
                f"accepted_fact_changes[{index}].evidence_ids",
            )
        }
        assert evidence_ids and evidence_ids <= set(evidence_spans), (
            "no accepted fact change may escape the retained evidence closure"
        )


def _file_replay_invocation() -> _FileReplayInvocation:
    public = import_module("nodetrust_simulation")
    candidate = getattr(public, "invoke_file_replay", None)
    assert callable(candidate), "T424 requires the accepted public invoke_file_replay boundary"
    return cast(_FileReplayInvocation, candidate)


def _recording_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _install_network_tripwire(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    attempts: list[str] = []

    def deny_network(*args: object, **kwargs: object) -> NoReturn:
        del args, kwargs
        attempts.append("network")
        raise AssertionError("retained replay attempted DNS or socket networking")

    for name in ("create_connection", "getaddrinfo", "socket"):
        monkeypatch.setattr(socket, name, deny_network)
    return attempts


def _invoke(
    retained: _Artifacts,
    *,
    scenario_path: str | None = None,
) -> _ReplayResult:
    replay_of = _uuid(retained.descriptor.get("replay_of"), "descriptor.replay_of")
    execution_order = tuple(
        _string(value, "descriptor.execution_order")
        for value in _array(retained.descriptor.get("execution_order"), "execution_order")
    )
    return _file_replay_invocation()(
        _run_input(retained),
        config_root=retained.paths.config.parent,
        config_path=retained.paths.config.name,
        scenario_root=retained.paths.scenario.parent,
        scenario_path=scenario_path or retained.paths.scenario.name,
        recordings_root=retained.paths.recording_directory,
        run_id=REPLAY_RUN_ID,
        replay_of=replay_of,
        execution_order=execution_order,
        max_file_bytes=MAX_FILE_BYTES,
    )


def _content_entries(manifest: Mapping[str, object]) -> list[_JsonObject]:
    return [
        _object(value, f"content_manifest.artifacts[{index}]")
        for index, value in enumerate(
            _array(manifest.get("artifacts"), "content_manifest.artifacts")
        )
    ]


def _verify_closed_tree(retained: _Artifacts) -> None:
    manifest = retained.content_manifest
    _exact_keys(manifest, {"schema_version", "manifest_digest", "artifacts"}, "content manifest")
    assert manifest.get("schema_version") == "1.0.0"
    entries = _content_entries(manifest)
    for index, entry in enumerate(entries):
        _exact_keys(entry, {"kind", "path", "sha256"}, f"content_manifest.artifacts[{index}]")
    raw_paths = [_string(entry.get("path"), "artifact.path") for entry in entries]
    assert raw_paths == sorted(raw_paths), "content manifest must use stable path order"
    assert len(raw_paths) == len(set(raw_paths))
    assert manifest.get("manifest_digest") == _artifact_digest(
        {"schema_version": manifest.get("schema_version"), "artifacts": entries}
    )

    expected: dict[Path, str] = {
        retained.paths.config: "run_config",
        retained.paths.scenario: "scenario",
        retained.paths.descriptor: "replay_descriptor",
        retained.paths.recording_manifest: "recording_manifest",
        **{path: "recording" for path in _response_paths(retained)},
    }
    declared: dict[Path, str] = {}
    for entry in entries:
        relative_path = Path(_string(entry.get("path"), "artifact.path"))
        assert not relative_path.is_absolute() and ".." not in relative_path.parts, (
            "content manifest paths must remain repository-relative and non-traversing"
        )
        artifact_path = retained.paths.root / relative_path
        try:
            artifact_path.resolve().relative_to(retained.paths.root.resolve())
        except ValueError as error:
            raise AssertionError("content manifest artifact escaped the repository") from error
        assert artifact_path.is_file() and not artifact_path.is_symlink(), (
            f"manifested artifact must be a regular in-tree file: {relative_path}"
        )
        assert entry.get("sha256") == _raw_digest(artifact_path.read_bytes()), (
            f"manifest digest mismatch for {relative_path}"
        )
        declared[artifact_path] = _string(entry.get("kind"), "artifact.kind")
    assert declared == expected, "content manifest must cover exactly the executable MIL-1 set"

    scenario_files = {
        path
        for path in retained.paths.scenario.parent.glob(f"{SCENARIO_ID}*")
        if path.is_file() or path.is_symlink()
    }
    assert scenario_files == {
        retained.paths.scenario,
        retained.paths.descriptor,
        retained.paths.content_manifest,
    }, "the scenario identity prefix must contain no undeclared material"
    recording_files = {
        path
        for path in retained.paths.recording_directory.rglob("*")
        if path.is_file() or path.is_symlink()
    }
    assert recording_files == {
        retained.paths.recording_manifest,
        *_response_paths(retained),
    }, "the recording directory must contain exactly its manifest and addressed responses"


def _copy_corpus(tmp_path: Path, retained: _Artifacts) -> _Artifacts:
    copied_root = tmp_path / "repository"
    copied_paths = _CorpusPaths(copied_root)
    for source, destination in (
        (retained.paths.config, copied_paths.config),
        (retained.paths.scenario, copied_paths.scenario),
        (retained.paths.descriptor, copied_paths.descriptor),
        (retained.paths.content_manifest, copied_paths.content_manifest),
    ):
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    copied_paths.recording_directory.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(retained.paths.recording_directory, copied_paths.recording_directory)
    return _load_artifacts(copied_root)


def test_t424_retained_mil_1_replay_anchors_exist_together() -> None:
    paths = _CorpusPaths(REPOSITORY_ROOT)
    missing = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in _missing_anchors(paths)]
    assert not missing, (
        "T424 requires one repository-retained executable MIL-1 replay corpus; "
        "missing or symlinked: " + ", ".join(missing)
    )


def test_selected_config_scenario_and_descriptor_have_one_exact_identity(
    retained_corpus: _Artifacts,
) -> None:
    run_schema = _schema(RUN_CONFIG_SCHEMA_PATH)
    world_clock_schema = _schema(WORLD_CLOCK_SCHEMA_PATH)
    model_schema = _schema(MODEL_ASSIGNMENT_SCHEMA_PATH)
    run_validator = _schema_validator(
        run_schema,
        resources=(run_schema, world_clock_schema, model_schema),
    )
    run_errors = _schema_errors(run_validator, retained_corpus.config)
    assert not run_errors, "MIL-1 RunConfig is invalid:\n" + "\n".join(run_errors)
    config_projection = _config_projection(retained_corpus.config, run_schema)
    raw_config_hash = _string(retained_corpus.config.get("config_hash"), "config.config_hash")
    assert raw_config_hash == _raw_digest(_canonical_bytes(config_projection))
    assert len(raw_config_hash) == 64 and not raw_config_hash.startswith(SHA256_PREFIX)

    scenario_schema = _schema(SIM_SCENARIO_SCHEMA_PATH)
    scenario_validator = _schema_validator(
        scenario_schema,
        resources=(scenario_schema, world_clock_schema),
    )
    scenario_errors = _schema_errors(scenario_validator, retained_corpus.scenario)
    assert not scenario_errors, "MIL-1 SimScenario is invalid:\n" + "\n".join(
        scenario_errors
    )
    assert retained_corpus.scenario.get("scenario_id") == SCENARIO_ID
    assert retained_corpus.scenario.get("scenario_digest") == _raw_digest(
        _canonical_bytes(
            {
                key: value
                for key, value in retained_corpus.scenario.items()
                if key != "scenario_digest"
            }
        )
    )

    config_clock = _object(retained_corpus.config.get("world_clock"), "config.world_clock")
    scenario_clock = _object(retained_corpus.scenario.get("world_clock"), "scenario.world_clock")
    assert config_clock == scenario_clock
    provenance = _object(config_clock.get("provenance"), "world_clock.provenance")
    assert provenance == {
        "kind": "scenario",
        "reference": SCENARIO_ID,
        "version": retained_corpus.scenario.get("scenario_version"),
    }, "WorldClock carries scenario identity; filesystem selection belongs outside that identity"
    snapshot = _object(retained_corpus.scenario.get("source_snapshot"), "scenario.source_snapshot")
    source_policy = _object(retained_corpus.config.get("source_policy"), "config.source_policy")
    assert source_policy.get("snapshot_digest") == snapshot.get("sha256")

    _exact_keys(
        retained_corpus.descriptor,
        {"run_input", "replay_of", "execution_order"},
        "one-day replay descriptor",
    )
    replay_of = _uuid(retained_corpus.descriptor.get("replay_of"), "descriptor.replay_of")
    assert replay_of != REPLAY_RUN_ID
    run_input = _run_input(retained_corpus)
    _exact_keys(
        run_input,
        {
            "schema_version",
            "contract_versions",
            "config",
            "config_hash",
            "world_clock",
            "source_snapshot_digest",
            "seed",
            "typed_input",
            "requests",
        },
        "descriptor.run_input",
    )
    assert run_input.get("config") == retained_corpus.config
    assert run_input.get("config_hash") == raw_config_hash
    assert run_input.get("world_clock") == scenario_clock
    assert run_input.get("source_snapshot_digest") == f"{SHA256_PREFIX}{snapshot.get('sha256')}"
    assert run_input.get("seed") == scenario_clock.get("seed")
    assert run_input.get("typed_input") == {"scenario_id": SCENARIO_ID}

    requests = _requests_by_hash(retained_corpus)
    assert requests, "one-day replay requires at least one exact recorded request"
    execution_order = [
        _string(value, "descriptor.execution_order")
        for value in _array(retained_corpus.descriptor.get("execution_order"), "execution_order")
    ]
    request_ids = [
        _string(request.get("request_id"), "request.request_id") for request in requests.values()
    ]
    assert len(execution_order) == len(set(execution_order))
    assert set(execution_order) == set(request_ids)
    assert {request.get("kind") for request in requests.values()} == {"source", "model"}
    for request in requests.values():
        assert "config_hash" not in request, (
            "a request cannot depend on the resultant RunConfig whose recording digest "
            "already depends on that request"
        )
        assert not any(
            value in {raw_config_hash, f"{SHA256_PREFIX}{raw_config_hash}"}
            for _, _, value in _iter_named_values(request)
            if isinstance(value, str)
        ), "request identity must be computable before the resultant config hash"
        assert request.get("source_snapshot_digest") == run_input.get("source_snapshot_digest")
        assert request.get("seed") == run_input.get("seed")

    recording = _object(retained_corpus.config.get("recording"), "config.recording")
    assert recording == {
        "mode": "replay",
        "format_version": recording.get("format_version"),
        "recording_set_digest": recording.get("recording_set_digest"),
        "capture_responses": False,
        "network_policy": "deny",
        "on_miss": "incomplete",
    }
    assert recording.get("recording_set_digest") == _raw_digest(
        _canonical_bytes(retained_corpus.recording_manifest)
    )


def test_recordings_close_every_request_document_and_evidence_span(
    retained_corpus: _Artifacts,
) -> None:
    _exact_keys(retained_corpus.recording_manifest, {"schema_version", "recordings"}, "recordings")
    assert retained_corpus.recording_manifest.get("schema_version") == "1.0.0"
    responses = _responses(retained_corpus)
    assert responses
    for response in responses.values():
        for field in ("coverage", "explicit_unknowns", "failure_categories", "open_questions"):
            assert isinstance(response.get(field), list), f"recorded response needs {field}"
        assert response.get("failure_categories") == []
    _recorded_evidence_closure(retained_corpus)


def test_retained_bundle_executes_to_a_completed_canonical_result_without_network(
    retained_corpus: _Artifacts,
) -> None:
    scenario_before = retained_corpus.paths.scenario.read_bytes()
    recordings_before = _recording_snapshot(retained_corpus.paths.recording_directory)

    with pytest.MonkeyPatch.context() as monkeypatch:
        attempts = _install_network_tripwire(monkeypatch)
        result = _invoke(retained_corpus)

    assert attempts == []
    assert retained_corpus.paths.scenario.read_bytes() == scenario_before
    assert _recording_snapshot(retained_corpus.paths.recording_directory) == recordings_before
    assert result.envelope.mode == "replay"
    assert result.envelope.replay_of == _uuid(
        retained_corpus.descriptor.get("replay_of"), "descriptor.replay_of"
    )
    assert result.envelope.status == "completed"
    assert result.semantic_artifact.get("status") == "completed"
    assert result.semantic_bytes == _canonical_bytes(result.semantic_artifact)
    assert result.semantic_digest == f"{SHA256_PREFIX}{_raw_digest(result.semantic_bytes)}"
    assert result.request_hashes == tuple(sorted(_requests_by_hash(retained_corpus)))
    run_input = _run_input(retained_corpus)
    assert result.semantic_artifact.get("config_hash") == run_input.get("config_hash")
    assert result.semantic_artifact.get("world_clock") == run_input.get("world_clock")
    assert result.semantic_artifact.get("source_snapshot_digest") == run_input.get(
        "source_snapshot_digest"
    )


def test_content_manifest_closes_the_exact_executable_mil_1_tree(
    retained_corpus: _Artifacts,
) -> None:
    _verify_closed_tree(retained_corpus)


def test_retained_replay_contains_no_secret_or_producer_visible_oracle(
    retained_corpus: _Artifacts,
) -> None:
    scenario_producer_projection = {
        key: value
        for key, value in retained_corpus.scenario.items()
        if key != "expected_label_source"
    }
    responses = tuple(_responses(retained_corpus).values())
    producer_documents: tuple[object, ...] = (
        retained_corpus.config,
        scenario_producer_projection,
        retained_corpus.descriptor,
        retained_corpus.recording_manifest,
        retained_corpus.content_manifest,
        *responses,
    )
    secret_paths = [
        "/".join(path)
        for document in producer_documents
        for path, key, _ in _iter_named_values(document)
        if key.casefold() in FORBIDDEN_SECRET_KEYS
    ]
    assert not secret_paths, f"retained replay contains secret-bearing fields: {secret_paths!r}"
    label_paths = [
        "/".join(path)
        for document in producer_documents
        for path, key, _ in _iter_named_values(document)
        if key.casefold() in FORBIDDEN_PRODUCER_LABEL_KEYS
    ]
    assert not label_paths, f"evaluator labels crossed into Producer replay: {label_paths!r}"

    label_descriptor = _object(
        retained_corpus.scenario.get("expected_label_source"),
        "scenario.expected_label_source",
    )
    _exact_keys(
        label_descriptor,
        {"kind", "artifact_id", "schema_version", "sha256", "access_scope"},
        "scenario.expected_label_source",
    )
    assert label_descriptor.get("access_scope") == "evaluator_only"
    assert all(
        "oracle" not in _string(entry.get("path"), "artifact.path").casefold()
        and "sealed" not in _string(entry.get("path"), "artifact.path").casefold()
        and _string(entry.get("kind"), "artifact.kind") != "oracle"
        for entry in _content_entries(retained_corpus.content_manifest)
    ), "the replay content manifest must not retain an oracle or sealed artifact"
    assert not (retained_corpus.paths.scenario.parent / f"{SCENARIO_ID}.oracle.json").exists()


@pytest.mark.parametrize(
    "case",
    ("missing", "extra", "tampered", "symlink", "path-escape"),
)
def test_copied_retained_tree_rejects_open_or_changed_material_without_network(
    retained_corpus: _Artifacts,
    tmp_path: Path,
    case: str,
) -> None:
    copied = _copy_corpus(tmp_path, retained_corpus)
    response_path = _response_paths(copied)[0]
    if case == "missing":
        response_path.unlink()
    elif case == "extra":
        (copied.paths.recording_directory / ("f" * 64)).write_bytes(b"{}")
    elif case == "tampered":
        copied.paths.scenario.write_bytes(copied.paths.scenario.read_bytes() + b" ")
    elif case == "symlink":
        outside = tmp_path / "outside-recording"
        outside.write_bytes(response_path.read_bytes())
        response_path.unlink()
        response_path.symlink_to(outside)
    else:
        assert case == "path-escape"
        manifest = copied.content_manifest
        entries = _content_entries(manifest)
        entries[0]["path"] = "../outside.json"
        manifest["manifest_digest"] = _artifact_digest(
            {"schema_version": manifest.get("schema_version"), "artifacts": entries}
        )
        _write_canonical_json(copied.paths.content_manifest, manifest)
        copied = _load_artifacts(copied.paths.root)

    with pytest.MonkeyPatch.context() as monkeypatch:
        attempts = _install_network_tripwire(monkeypatch)
        with pytest.raises(AssertionError):
            _verify_closed_tree(copied)

    assert attempts == []


def test_missing_exact_recording_is_incomplete_and_path_escape_is_rejected_offline(
    retained_corpus: _Artifacts,
    tmp_path: Path,
) -> None:
    copied = _copy_corpus(tmp_path, retained_corpus)
    missing_hash = _string(
        _manifest_entries(copied.recording_manifest)[0].get("request_hash"),
        "recording.request_hash",
    )
    _response_paths(copied)[0].unlink()

    with pytest.MonkeyPatch.context() as monkeypatch:
        attempts = _install_network_tripwire(monkeypatch)
        incomplete = _invoke(copied)

    assert attempts == []
    assert incomplete.envelope.status == "incomplete"
    failures = _array(incomplete.semantic_artifact.get("failure_categories"), "failure_categories")
    assert any(
        _object(value, "failure").get("code") == "recording_miss"
        and _object(value, "failure").get("missing_request_hash") == missing_hash
        for value in failures
    )

    with pytest.MonkeyPatch.context() as monkeypatch:
        attempts = _install_network_tripwire(monkeypatch)
        with pytest.raises((OSError, RuntimeError, ValueError)):
            _invoke(retained_corpus, scenario_path="../outside.json")

    assert attempts == []
