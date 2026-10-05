"""Retained MIL-2 corpus readiness contract for EVAL-002/003 and INV-080.

The synthetic oracle is intentionally data, not evaluator logic.  These tests pin the
smallest executable seven-day corpus needed to measure daily change without teaching the
Producer its expected answers or treating a disappearing source as evidence of ending.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, NoReturn, Protocol, cast
from uuid import UUID

import pytest
import rfc8785

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]
type _JsonObject = dict[str, Any]

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCENARIO_ID = "86000000-0000-4000-8000-000000000001"
DATASET_ID = "mil-2-seven-day-synthetic"
FIRST_DAY = date(2026, 6, 1)
DAY_COUNT = 7
DATES = tuple(FIRST_DAY + timedelta(days=offset) for offset in range(DAY_COUNT))

CONFIG_PATH = REPOSITORY_ROOT / "experiments/configs/mil-2-synthetic.json"
SCENARIO_ROOT = REPOSITORY_ROOT / "experiments/scenarios"
TIMELINE_PATH = SCENARIO_ROOT / f"{SCENARIO_ID}.timeline.json"
SCENARIO_DIRECTORY = SCENARIO_ROOT / SCENARIO_ID
DAILY_SCENARIO_PATHS = tuple(
    SCENARIO_DIRECTORY / f"{simulated_date.isoformat()}.json" for simulated_date in DATES
)
ORACLE_PATH = SCENARIO_DIRECTORY / "oracle.json"
CONTENT_MANIFEST_PATH = SCENARIO_DIRECTORY / "manifest.json"
RECORDING_DIRECTORY = REPOSITORY_ROOT / "experiments/recordings" / SCENARIO_ID
RECORDING_MANIFEST_PATH = RECORDING_DIRECTORY / "manifest.json"

RUN_CONFIG_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/run_config.schema.json"
MODEL_ASSIGNMENT_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/model_assignment.schema.json"
WORLD_CLOCK_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/world_clock.schema.json"
SIM_SCENARIO_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/sim_scenario.schema.json"
EVIDENCE_SCHEMA_PATH = REPOSITORY_ROOT / "contracts/schema/evidence.schema.json"

SHA256_PREFIXED = "sha256:"
EXPECTED_ANCHORS = (
    CONFIG_PATH,
    TIMELINE_PATH,
    *DAILY_SCENARIO_PATHS,
    ORACLE_PATH,
    CONTENT_MANIFEST_PATH,
    RECORDING_MANIFEST_PATH,
)
FORBIDDEN_PRODUCER_LABEL_KEYS = frozenset(
    {
        "expected_answer",
        "expected_changes",
        "expected_facts",
        "expected_labels",
        "gold_facts",
        "gold_labels",
        "linked_answers",
        "resolved_entities",
    }
)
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


class _ValidationFailure(Protocol):
    absolute_path: Iterable[str | int]
    validator: object
    message: str


class _SchemaValidator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationFailure]: ...


class _CapturedCorpus(Protocol):
    @property
    def corpus_digest(self) -> str: ...


class _CorpusType(Protocol):
    def capture(
        self,
        *,
        corpus_id: UUID,
        captured_at: datetime,
        daily_run_inputs: Sequence[Mapping[str, object]],
        capture_run_ids: Mapping[date, UUID],
    ) -> _CapturedCorpus: ...


class _DuplicateKey(ValueError):
    pass


class _Artifacts(Protocol):
    config: _JsonObject
    timeline: _JsonObject
    scenarios: tuple[_JsonObject, ...]
    oracle: _JsonObject
    content_manifest: _JsonObject
    recording_manifest: _JsonObject


class _LoadedArtifacts:
    def __init__(self) -> None:
        self.config = _object(_load_json(CONFIG_PATH), CONFIG_PATH.name)
        self.timeline = _object(_load_json(TIMELINE_PATH), TIMELINE_PATH.name)
        self.scenarios = tuple(
            _object(_load_json(path), path.name) for path in DAILY_SCENARIO_PATHS
        )
        self.oracle = _object(_load_json(ORACLE_PATH), ORACLE_PATH.name)
        self.content_manifest = _object(
            _load_json(CONTENT_MANIFEST_PATH), CONTENT_MANIFEST_PATH.name
        )
        self.recording_manifest = _object(
            _load_json(RECORDING_MANIFEST_PATH), RECORDING_MANIFEST_PATH.name
        )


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
        pytest.fail(f"{path.relative_to(REPOSITORY_ROOT)} must be strict readable JSON: {error}")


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
    return parsed.astimezone(UTC)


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
    return f"{SHA256_PREFIXED}{_raw_digest(_canonical_bytes(value))}"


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


def _schema(path: Path) -> _JsonObject:
    return _object(_load_json(path), path.name)


def _missing_anchors() -> tuple[Path, ...]:
    return tuple(
        path
        for path in EXPECTED_ANCHORS
        if not path.is_file() or path.is_symlink()
    )


@pytest.fixture(scope="module")
def retained_corpus() -> _Artifacts:
    if _missing_anchors():
        pytest.skip("the dedicated T417 presence test owns the intentional retained-corpus red")
    return cast(_Artifacts, _LoadedArtifacts())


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
        assert len(parts) == 1 and pointer.startswith("/"), (
            f"T417 supports the accepted top-level RunConfig projection, got {pointer!r}"
        )
        projection[parts[0]] = config[parts[0]]
    return projection


def _timeline_days(timeline: Mapping[str, object]) -> list[_JsonObject]:
    return [
        _object(value, f"timeline.days[{index}]")
        for index, value in enumerate(_array(timeline.get("days"), "timeline.days"))
    ]


def _oracle_days(oracle: Mapping[str, object]) -> list[_JsonObject]:
    return [
        _object(value, f"oracle.days[{index}]")
        for index, value in enumerate(_array(oracle.get("days"), "oracle.days"))
    ]


def _manifest_entries(manifest: Mapping[str, object]) -> list[_JsonObject]:
    return [
        _object(value, f"recordings[{index}]")
        for index, value in enumerate(_array(manifest.get("recordings"), "recordings"))
    ]


def _response_paths(manifest: Mapping[str, object]) -> tuple[Path, ...]:
    return tuple(
        RECORDING_DIRECTORY
        / _string(entry.get("request_hash"), "recording.request_hash").removeprefix(
            SHA256_PREFIXED
        )
        for entry in _manifest_entries(manifest)
    )


def _request_by_hash(timeline: Mapping[str, object]) -> dict[str, _JsonObject]:
    result: dict[str, _JsonObject] = {}
    for day_index, day in enumerate(_timeline_days(timeline)):
        run_input = _object(day.get("run_input"), f"timeline.days[{day_index}].run_input")
        for request_index, value in enumerate(
            _array(run_input.get("requests"), f"timeline.days[{day_index}].run_input.requests")
        ):
            request = _object(value, f"day[{day_index}].requests[{request_index}]")
            request_hash = _artifact_digest(request)
            assert request_hash not in result, (
                f"daily request inputs must have unique exact hashes: {request_hash}"
            )
            result[request_hash] = request
    return result


def _recorded_documents(
    retained: _Artifacts,
) -> tuple[dict[str, _JsonObject], dict[str, datetime]]:
    requests = _request_by_hash(retained.timeline)
    entries = _manifest_entries(retained.recording_manifest)
    manifest_hashes = [_string(entry.get("request_hash"), "recording.request_hash") for entry in entries]
    assert manifest_hashes == sorted(manifest_hashes), "recording entries must use stable request-hash order"
    assert len(manifest_hashes) == len(set(manifest_hashes))
    assert set(manifest_hashes) == set(requests), (
        "the retained manifest must cover every exact daily request and no invented request"
    )

    documents: dict[str, _JsonObject] = {}
    publication_times: dict[str, datetime] = {}
    for index, (entry, response_path) in enumerate(
        zip(entries, _response_paths(retained.recording_manifest), strict=True)
    ):
        _exact_keys(entry, {"request_hash", "response_sha256"}, f"recordings[{index}]")
        assert response_path.is_file() and not response_path.is_symlink(), (
            f"missing immutable recording {response_path.relative_to(REPOSITORY_ROOT)}"
        )
        response_bytes = response_path.read_bytes()
        expected_digest = _string(entry.get("response_sha256"), "response_sha256")
        assert expected_digest == _raw_digest(response_bytes), (
            f"recording bytes do not match {response_path.name} manifest identity"
        )
        response = _object(_load_json(response_path), response_path.name)
        assert response_bytes == _canonical_bytes(response), (
            f"{response_path.relative_to(REPOSITORY_ROOT)} must retain canonical JSON bytes"
        )
        request = requests[_string(entry.get("request_hash"), "request_hash")]
        assert response.get("request_id") == request.get("request_id")
        typed_outputs = _object(response.get("typed_outputs"), "recording.typed_outputs")
        raw_documents = typed_outputs.get("documents", [])
        for document_index, raw_document in enumerate(
            _array(raw_documents, "recording.typed_outputs.documents")
        ):
            document = _object(raw_document, f"recording.documents[{document_index}]")
            required = {
                "content",
                "content_sha256",
                "document_version_id",
                "published_at",
                "source_id",
            }
            assert required <= set(document), (
                f"recorded document is missing evidence-address fields: {sorted(required - set(document))}"
            )
            document_id = str(_uuid(document.get("document_version_id"), "document_version_id"))
            _uuid(document.get("source_id"), "source_id")
            content = _string(document.get("content"), f"document[{document_id}].content")
            assert document.get("content_sha256") == _raw_digest(content.encode("utf-8"))
            published_at = _timestamp(document.get("published_at"), "document.published_at")
            if document_id in documents:
                assert document == documents[document_id], (
                    f"document version {document_id} changed across immutable recordings"
                )
            documents[document_id] = document
            publication_times[document_id] = published_at
    return documents, publication_times


def _scenario_by_date(retained: _Artifacts) -> dict[date, _JsonObject]:
    result: dict[date, _JsonObject] = {}
    for scenario in retained.scenarios:
        raw_date = _string(scenario.get("simulated_date"), "scenario.simulated_date")
        simulated_date = date.fromisoformat(raw_date)
        assert simulated_date not in result
        result[simulated_date] = scenario
    return result


def _canonical_fact_key(fact: Mapping[str, object]) -> str:
    return _artifact_digest(
        {
            "object": fact["object"],
            "predicate": fact["predicate"],
            "subject_id": fact["subject_id"],
        }
    )


def _canonical_change_key(
    *,
    simulated_date: str,
    operation: str,
    fact_key: str,
) -> str:
    return _artifact_digest(
        {
            "fact_key": fact_key,
            "operation": operation,
            "simulated_date": simulated_date,
        }
    )


def _assert_evidence_span(
    evidence: _JsonObject,
    *,
    documents: Mapping[str, _JsonObject],
    publication_times: Mapping[str, datetime],
    simulated_date: date,
    validator: _SchemaValidator,
) -> str:
    errors = _schema_errors(validator, evidence)
    assert not errors, "oracle EvidenceSpan is invalid:\n" + "\n".join(errors)
    document_id = _string(evidence.get("document_version_id"), "evidence.document_version_id")
    assert document_id in documents, (
        f"oracle evidence {evidence.get('evidence_id')!r} has no retained recorded document"
    )
    document = documents[document_id]
    content = _string(document.get("content"), f"document[{document_id}].content")
    start = _integer(evidence.get("start_offset"), "evidence.start_offset")
    end = _integer(evidence.get("end_offset"), "evidence.end_offset")
    assert start < end <= len(content), "evidence offsets must select retained document text"
    assert evidence.get("quoted_text") == content[start:end], (
        "oracle evidence must equal the exact half-open span in retained response bytes"
    )
    entailment = _object(evidence.get("entailment"), "evidence.entailment")
    assert entailment.get("verdict") == "entailed", "expected facts require entailed evidence"
    day_end = datetime.combine(simulated_date, time.max, UTC)
    assert publication_times[document_id] <= day_end, "future evidence cannot label an earlier day"
    assert _timestamp(entailment.get("judged_at"), "evidence.entailment.judged_at") <= day_end
    return document_id


def _fail(message: str) -> NoReturn:
    pytest.fail(message)


def test_t417_mil_2_retained_corpus_artifacts_exist_together() -> None:
    missing = [path.relative_to(REPOSITORY_ROOT).as_posix() for path in _missing_anchors()]
    assert not missing, (
        "T417 requires one retained executable MIL-2 synthetic corpus; missing or symlinked: "
        + ", ".join(missing)
    )


def test_mil_2_run_config_is_schema_valid_content_addressed_and_offline(
    retained_corpus: _Artifacts,
) -> None:
    run_schema = _schema(RUN_CONFIG_SCHEMA_PATH)
    world_clock_schema = _schema(WORLD_CLOCK_SCHEMA_PATH)
    model_schema = _schema(MODEL_ASSIGNMENT_SCHEMA_PATH)
    validator = _schema_validator(
        run_schema,
        resources=(run_schema, world_clock_schema, model_schema),
    )
    errors = _schema_errors(validator, retained_corpus.config)
    assert not errors, "MIL-2 RunConfig is invalid:\n" + "\n".join(errors)

    projection = _config_projection(retained_corpus.config, run_schema)
    raw_config_hash = _string(retained_corpus.config.get("config_hash"), "config.config_hash")
    assert raw_config_hash == _raw_digest(_canonical_bytes(projection))
    assert len(raw_config_hash) == 64 and not raw_config_hash.startswith(SHA256_PREFIXED)
    clock = _object(retained_corpus.config.get("world_clock"), "config.world_clock")
    provenance = _object(clock.get("provenance"), "config.world_clock.provenance")
    recording = _object(retained_corpus.config.get("recording"), "config.recording")
    orchestration = _object(retained_corpus.config.get("orchestration"), "config.orchestration")
    assert clock.get("mode") == "synthetic"
    assert provenance.get("kind") == "scenario"
    assert provenance.get("reference") == SCENARIO_ID
    assert recording == {
        "mode": "replay",
        "format_version": recording.get("format_version"),
        "recording_set_digest": recording.get("recording_set_digest"),
        "capture_responses": False,
        "network_policy": "deny",
        "on_miss": "incomplete",
    }
    assert orchestration.get("concurrency_mode") == "deterministic"

    denied = set(
        _array(
            _object(retained_corpus.config.get("source_policy"), "source_policy").get(
                "denied_adapters"
            ),
            "source_policy.denied_adapters",
        )
    )
    assert {"opensanctions", "prelinked_sanctions_graph"} <= denied

    dataset = _object(retained_corpus.oracle.get("dataset"), "oracle.dataset")
    dataset_version = _raw_digest(_canonical_bytes(dataset))
    scope = _object(retained_corpus.config.get("scope"), "config.scope")
    assert retained_corpus.oracle.get("dataset_version") == dataset_version
    assert scope.get("dataset_version") == dataset_version


def test_mil_2_timeline_is_exactly_seven_consecutive_content_addressed_days(
    retained_corpus: _Artifacts,
) -> None:
    timeline = retained_corpus.timeline
    _exact_keys(
        timeline,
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
        },
        "timeline",
    )
    assert timeline.get("schema_version") == "1.0.0"
    corpus_id = _uuid(timeline.get("corpus_id"), "timeline.corpus_id")
    captured_at = _timestamp(timeline.get("captured_at"), "timeline.captured_at")
    assert timeline.get("start_date") == DATES[0].isoformat()
    assert timeline.get("end_date") == DATES[-1].isoformat()
    assert timeline.get("day_count") == DAY_COUNT

    days = _timeline_days(timeline)
    assert len(days) == DAY_COUNT
    assert [day.get("simulated_date") for day in days] == [value.isoformat() for value in DATES]
    capture_run_ids: dict[date, UUID] = {}
    daily_inputs: list[Mapping[str, object]] = []
    config_schema = _schema(RUN_CONFIG_SCHEMA_PATH)
    expected_projection = _config_projection(retained_corpus.config, config_schema)
    raw_config_hash = _string(retained_corpus.config.get("config_hash"), "config.config_hash")
    runtime_config_hash = _artifact_digest(expected_projection)
    assert runtime_config_hash == f"{SHA256_PREFIXED}{raw_config_hash}"
    scenarios = _scenario_by_date(retained_corpus)
    for index, (expected_date, day) in enumerate(zip(DATES, days, strict=True)):
        _exact_keys(day, {"simulated_date", "capture_run_id", "run_input"}, f"timeline.days[{index}]")
        capture_run_ids[expected_date] = _uuid(
            day.get("capture_run_id"), f"timeline.days[{index}].capture_run_id"
        )
        run_input = _object(day.get("run_input"), f"timeline.days[{index}].run_input")
        daily_inputs.append(run_input)
        scenario = scenarios[expected_date]
        assert run_input.get("config") == expected_projection
        assert run_input.get("config_hash") == runtime_config_hash
        assert run_input.get("config_hash") == _artifact_digest(
            _object(run_input.get("config"), f"timeline.days[{index}].run_input.config")
        )
        assert run_input.get("world_clock") == scenario.get("world_clock")
        assert run_input.get("source_snapshot") == scenario.get("source_snapshot")
        snapshot = _object(scenario.get("source_snapshot"), "scenario.source_snapshot")
        assert run_input.get("source_snapshot_digest") == (
            f"{SHA256_PREFIXED}{snapshot.get('sha256')}"
        )
        assert run_input.get("seed") == _object(
            scenario.get("world_clock"), "scenario.world_clock"
        ).get("seed")
        assert run_input.get("typed_input") == {
            "scenario_id": SCENARIO_ID,
            "simulated_date": expected_date.isoformat(),
        }
        requests = _array(run_input.get("requests"), f"timeline.days[{index}].requests")
        assert requests, "every retained day requires at least one exact recorded request"
        for request_index, raw_request in enumerate(requests):
            request = _object(raw_request, f"day[{index}].requests[{request_index}]")
            assert "config_hash" not in request, (
                "a request cannot carry the resultant config hash whose projection already "
                "contains the request-addressed recording manifest"
            )
            assert not any(
                value in {raw_config_hash, runtime_config_hash}
                for _, _, value in _iter_named_values(request)
                if isinstance(value, str)
            ), "recording request bytes must be independent of the resultant config identity"
            assert request.get("source_snapshot_digest") == run_input.get(
                "source_snapshot_digest"
            )
            assert request.get("seed") == run_input.get("seed")

    assert len(set(capture_run_ids.values())) == DAY_COUNT
    corpus_module = import_module("nodetrust_simulation")
    corpus_type = cast(_CorpusType, getattr(corpus_module, "DatedReplayCorpus"))
    captured = corpus_type.capture(
        corpus_id=corpus_id,
        captured_at=captured_at,
        daily_run_inputs=daily_inputs,
        capture_run_ids=capture_run_ids,
    )
    assert timeline.get("corpus_digest") == captured.corpus_digest


def test_every_mil_2_day_is_a_schema_valid_scenario_with_isolated_labels(
    retained_corpus: _Artifacts,
) -> None:
    scenario_schema = _schema(SIM_SCENARIO_SCHEMA_PATH)
    world_clock_schema = _schema(WORLD_CLOCK_SCHEMA_PATH)
    validator = _schema_validator(
        scenario_schema,
        resources=(scenario_schema, world_clock_schema),
    )
    oracle_sha256 = _raw_digest(ORACLE_PATH.read_bytes())
    documents, publication_times = _recorded_documents(retained_corpus)

    for expected_date, scenario in zip(DATES, retained_corpus.scenarios, strict=True):
        errors = _schema_errors(validator, scenario)
        assert not errors, f"{expected_date} SimScenario is invalid:\n" + "\n".join(errors)
        assert scenario.get("scenario_id") == SCENARIO_ID
        assert scenario.get("simulated_date") == expected_date.isoformat()
        assert scenario.get("scenario_digest") == _raw_digest(
            _canonical_bytes(
                {key: value for key, value in scenario.items() if key != "scenario_digest"}
            )
        )
        expected_labels = _object(
            scenario.get("expected_label_source"), "scenario.expected_label_source"
        )
        assert expected_labels.get("artifact_id") == retained_corpus.oracle.get("artifact_id")
        assert expected_labels.get("sha256") == oracle_sha256
        assert not any(
            key.casefold() in FORBIDDEN_PRODUCER_LABEL_KEYS
            for _, key, _ in _iter_named_values(
                {key: value for key, value in scenario.items() if key != "expected_label_source"}
            )
        )

        clock = _object(scenario.get("world_clock"), "scenario.world_clock")
        as_of = _timestamp(clock.get("as_of"), "scenario.world_clock.as_of")
        assert as_of.date() == expected_date
        provenance = _object(clock.get("provenance"), "scenario.world_clock.provenance")
        assert provenance.get("reference") == SCENARIO_ID
        snapshot = _object(scenario.get("source_snapshot"), "scenario.source_snapshot")
        snapshot_documents = {
            _string(value, "source_snapshot.document_version_id")
            for value in _array(
                snapshot.get("document_version_ids"), "source_snapshot.document_version_ids"
            )
        }
        snapshot_sources = {
            _string(value, "source_snapshot.source_id")
            for value in _array(snapshot.get("source_ids"), "source_snapshot.source_ids")
        }
        assert snapshot_documents <= set(documents), (
            f"{expected_date} source snapshot names an unretained document"
        )
        assert all(
            documents[item].get("source_id") in snapshot_sources for item in snapshot_documents
        ), f"{expected_date} recorded documents must belong to a declared snapshot source"
        assert all(publication_times[item].date() <= expected_date for item in snapshot_documents)
        for injection_index, raw_injection in enumerate(
            _array(scenario.get("injections"), "scenario.injections")
        ):
            injection = _object(raw_injection, f"scenario.injections[{injection_index}]")
            assert _timestamp(injection.get("occurs_at"), "injection.occurs_at").date() == expected_date


def test_recording_manifest_covers_exact_requests_and_immutable_response_bytes(
    retained_corpus: _Artifacts,
) -> None:
    manifest = retained_corpus.recording_manifest
    _exact_keys(manifest, {"schema_version", "recordings"}, "recording manifest")
    assert manifest.get("schema_version") == "1.0.0"
    documents, _ = _recorded_documents(retained_corpus)
    assert documents, "the retained corpus needs evidence-bearing recorded documents"

    manifest_digest = _artifact_digest(manifest)
    assert retained_corpus.timeline.get("recording_manifest_sha256") == manifest_digest
    recording = _object(retained_corpus.config.get("recording"), "config.recording")
    assert recording.get("recording_set_digest") == manifest_digest.removeprefix(
        SHA256_PREFIXED
    )


def test_oracle_has_deterministic_change_keys_evidence_and_explicit_unknowns(
    retained_corpus: _Artifacts,
) -> None:
    oracle = retained_corpus.oracle
    _exact_keys(
        oracle,
        {"schema_version", "artifact_id", "scenario_id", "dataset", "dataset_version", "days"},
        "oracle",
    )
    assert oracle.get("schema_version") == "1.0.0"
    _uuid(oracle.get("artifact_id"), "oracle.artifact_id")
    assert oracle.get("scenario_id") == SCENARIO_ID
    dataset = _object(oracle.get("dataset"), "oracle.dataset")
    _exact_keys(
        dataset,
        {"dataset_id", "scenario_id", "start_date", "end_date", "day_count"},
        "oracle.dataset",
    )
    assert dataset == {
        "dataset_id": DATASET_ID,
        "scenario_id": SCENARIO_ID,
        "start_date": DATES[0].isoformat(),
        "end_date": DATES[-1].isoformat(),
        "day_count": DAY_COUNT,
    }
    dataset_version = _raw_digest(_canonical_bytes(dataset))
    assert oracle.get("dataset_version") == dataset_version

    days = _oracle_days(oracle)
    assert len(days) == DAY_COUNT
    assert [day.get("simulated_date") for day in days] == [value.isoformat() for value in DATES]
    scenarios = _scenario_by_date(retained_corpus)
    documents, publication_times = _recorded_documents(retained_corpus)
    evidence_validator = _schema_validator(_schema(EVIDENCE_SCHEMA_PATH))

    required_operations = {"CREATE", "MAINTAIN", "RETIRE"}
    observed_operations: set[str] = set()
    active_facts: set[str] = set()
    saw_explicit_unknown = False
    saw_source_disappearance = False

    for day_index, (simulated_date, day) in enumerate(zip(DATES, days, strict=True)):
        label = f"oracle.days[{day_index}]"
        _exact_keys(
            day,
            {
                "simulated_date",
                "identity",
                "expected_changes",
                "coverage",
                "source_disappearances",
            },
            label,
        )
        identity = _object(day.get("identity"), f"{label}.identity")
        assert identity == {
            "dataset_id": DATASET_ID,
            "dataset_version": dataset_version,
            "config_hash": retained_corpus.config.get("config_hash"),
            "tier": "T1",
            "quadrant": "①",
        }, "every daily label must carry its complete comparable metric identity"

        raw_changes = _array(day.get("expected_changes"), f"{label}.expected_changes")
        changes = [
            _object(value, f"{label}.expected_changes[{index}]")
            for index, value in enumerate(raw_changes)
        ]
        change_keys = [
            _string(change.get("change_key"), f"{label}.change_key") for change in changes
        ]
        assert change_keys == sorted(change_keys), "expected changes require stable key order"
        assert len(change_keys) == len(set(change_keys))

        day_snapshot = _object(
            scenarios[simulated_date].get("source_snapshot"), "scenario.source_snapshot"
        )
        day_document_ids = {
            _string(value, "source_snapshot.document_version_id")
            for value in _array(
                day_snapshot.get("document_version_ids"), "source_snapshot.document_version_ids"
            )
        }
        changes_by_fact: dict[str, str] = {}
        for change_index, change in enumerate(changes):
            change_label = f"{label}.expected_changes[{change_index}]"
            _exact_keys(
                change,
                {"change_key", "fact_key", "operation", "cause", "fact", "evidence"},
                change_label,
            )
            operation = _string(change.get("operation"), f"{change_label}.operation")
            assert operation in required_operations
            observed_operations.add(operation)
            fact = _object(change.get("fact"), f"{change_label}.fact")
            _exact_keys(fact, {"subject_id", "predicate", "object"}, f"{change_label}.fact")
            _uuid(fact.get("subject_id"), f"{change_label}.fact.subject_id")
            _string(fact.get("predicate"), f"{change_label}.fact.predicate")
            assert fact.get("object") is not None, f"{change_label}.fact.object must be explicit"
            fact_key = _string(change.get("fact_key"), f"{change_label}.fact_key")
            assert fact_key == _canonical_fact_key(fact)
            assert change.get("change_key") == _canonical_change_key(
                simulated_date=simulated_date.isoformat(),
                operation=operation,
                fact_key=fact_key,
            )
            assert fact_key not in changes_by_fact, "one fact has multiple labels on one day"
            changes_by_fact[fact_key] = operation

            required_cause = {
                "CREATE": "positive_evidence",
                "MAINTAIN": "retained_support",
                "RETIRE": "positive_end_evidence",
            }[operation]
            assert change.get("cause") == required_cause
            evidence_items = [
                _object(value, f"{change_label}.evidence[{index}]")
                for index, value in enumerate(
                    _array(change.get("evidence"), f"{change_label}.evidence")
                )
            ]
            assert evidence_items, f"{operation} labels must be evidence-backed"
            evidence_document_ids = {
                _assert_evidence_span(
                    evidence,
                    documents=documents,
                    publication_times=publication_times,
                    simulated_date=simulated_date,
                    validator=evidence_validator,
                )
                for evidence in evidence_items
            }
            if operation in {"CREATE", "RETIRE"}:
                assert evidence_document_ids & day_document_ids, (
                    f"{operation} must be supported by positive evidence available that day"
                )

            if operation == "CREATE":
                assert fact_key not in active_facts, "CREATE must introduce a fact not already held"
                active_facts.add(fact_key)
            elif operation == "MAINTAIN":
                assert fact_key in active_facts, "MAINTAIN must preserve an already-held fact"
            else:
                assert fact_key in active_facts, "RETIRE must close an already-held fact"
                active_facts.remove(fact_key)

        coverage = _object(day.get("coverage"), f"{label}.coverage")
        _exact_keys(
            coverage,
            {"status", "evaluated_change_keys", "unknowns"},
            f"{label}.coverage",
        )
        assert coverage.get("status") in {"complete", "partial"}
        assert coverage.get("evaluated_change_keys") == change_keys
        unknowns = [
            _object(value, f"{label}.coverage.unknowns[{index}]")
            for index, value in enumerate(
                _array(coverage.get("unknowns"), f"{label}.coverage.unknowns")
            )
        ]
        saw_explicit_unknown = saw_explicit_unknown or bool(unknowns)
        for unknown_index, unknown in enumerate(unknowns):
            unknown_label = f"{label}.coverage.unknowns[{unknown_index}]"
            _exact_keys(
                unknown,
                {"kind", "source_id", "subject_id", "reason"},
                unknown_label,
            )
            assert unknown.get("kind") == "source_unavailable"
            _uuid(unknown.get("source_id"), f"{unknown_label}.source_id")
            _uuid(unknown.get("subject_id"), f"{unknown_label}.subject_id")
            _string(unknown.get("reason"), f"{unknown_label}.reason")

        disappearances = [
            _object(value, f"{label}.source_disappearances[{index}]")
            for index, value in enumerate(
                _array(day.get("source_disappearances"), f"{label}.source_disappearances")
            )
        ]
        if disappearances:
            saw_source_disappearance = True
            assert coverage.get("status") == "partial"
            scenario_injections = [
                _object(value, "scenario.injection")
                for value in _array(
                    scenarios[simulated_date].get("injections"), "scenario.injections"
                )
            ]
            dark_subjects = {
                _string(subject, "source_dark.affected_entity_id")
                for injection in scenario_injections
                if injection.get("kind") == "source_dark"
                for subject in _array(
                    injection.get("affected_entity_ids"), "source_dark.affected_entity_ids"
                )
            }
            assert dark_subjects, "a source-disappearance label needs a same-day source_dark case"
            for disappearance_index, disappearance in enumerate(disappearances):
                disappearance_label = f"{label}.source_disappearances[{disappearance_index}]"
                _exact_keys(
                    disappearance,
                    {"source_id", "affected_fact_keys", "expected_outcome"},
                    disappearance_label,
                )
                source_id = str(_uuid(disappearance.get("source_id"), f"{disappearance_label}.source_id"))
                assert disappearance.get("expected_outcome") == "MAINTAIN"
                affected_fact_keys = [
                    _string(value, f"{disappearance_label}.affected_fact_keys")
                    for value in _array(
                        disappearance.get("affected_fact_keys"),
                        f"{disappearance_label}.affected_fact_keys",
                    )
                ]
                assert affected_fact_keys
                assert all(changes_by_fact.get(fact_key) == "MAINTAIN" for fact_key in affected_fact_keys), (
                    "source disappearance must maintain affected facts, never label absence as RETIRE"
                )
                affected_subjects = {
                    _string(
                        _object(change.get("fact"), "change.fact").get("subject_id"),
                        "change.fact.subject_id",
                    )
                    for change in changes
                    if change.get("fact_key") in affected_fact_keys
                }
                assert affected_subjects <= dark_subjects
                assert any(
                    unknown.get("source_id") == source_id
                    and unknown.get("subject_id") in affected_subjects
                    for unknown in unknowns
                ), "source disappearance must remain an explicit coverage unknown"

    assert observed_operations == required_operations
    assert saw_explicit_unknown, "the corpus must exercise explicit unknown reporting"
    assert saw_source_disappearance, "the corpus must exercise absence without false retirement"


def test_content_manifest_closes_and_hashes_the_entire_mil_2_set(
    retained_corpus: _Artifacts,
) -> None:
    manifest = retained_corpus.content_manifest
    _exact_keys(manifest, {"schema_version", "manifest_digest", "artifacts"}, "content manifest")
    assert manifest.get("schema_version") == "1.0.0"
    raw_entries = _array(manifest.get("artifacts"), "content manifest.artifacts")
    entries = [
        _object(value, f"content manifest.artifacts[{index}]")
        for index, value in enumerate(raw_entries)
    ]
    for index, entry in enumerate(entries):
        _exact_keys(entry, {"kind", "path", "sha256"}, f"content manifest.artifacts[{index}]")
    paths = [_string(entry.get("path"), "artifact.path") for entry in entries]
    assert paths == sorted(paths), "content manifest must use stable repository-path order"
    assert len(paths) == len(set(paths))
    assert manifest.get("manifest_digest") == _artifact_digest(
        {"schema_version": manifest.get("schema_version"), "artifacts": entries}
    )

    expected: dict[Path, str] = {
        CONFIG_PATH: "run_config",
        TIMELINE_PATH: "timeline",
        ORACLE_PATH: "oracle",
        RECORDING_MANIFEST_PATH: "recording_manifest",
        **{path: "scenario" for path in DAILY_SCENARIO_PATHS},
        **{path: "recording" for path in _response_paths(retained_corpus.recording_manifest)},
    }
    for scenario in retained_corpus.scenarios:
        for entity_index, raw_entity in enumerate(
            _array(scenario.get("entities"), "scenario.entities")
        ):
            entity = _object(raw_entity, f"scenario.entities[{entity_index}]")
            fixture_ref = _string(entity.get("fixture_ref"), "entity.fixture_ref")
            fixture_path = (REPOSITORY_ROOT / fixture_ref).resolve()
            try:
                fixture_path.relative_to(SCENARIO_DIRECTORY.resolve())
            except ValueError:
                _fail("entity fixtures must remain inside the retained scenario directory")
            assert fixture_path.is_file() and not fixture_path.is_symlink()
            assert entity.get("fixture_sha256") == _raw_digest(fixture_path.read_bytes())
            expected[fixture_path] = "fixture"

    declared: dict[Path, str] = {}
    for entry in entries:
        relative_path = Path(_string(entry.get("path"), "artifact.path"))
        assert not relative_path.is_absolute() and ".." not in relative_path.parts
        artifact_path = (REPOSITORY_ROOT / relative_path).resolve()
        try:
            artifact_path.relative_to(REPOSITORY_ROOT)
        except ValueError:
            _fail("content manifest artifact escaped the repository")
        assert artifact_path.is_file() and not artifact_path.is_symlink()
        assert entry.get("sha256") == _raw_digest(artifact_path.read_bytes())
        declared[artifact_path] = _string(entry.get("kind"), "artifact.kind")

    assert declared == expected, "content manifest must cover exactly the executable MIL-2 set"
    scenario_files = {
        path.resolve()
        for path in SCENARIO_DIRECTORY.rglob("*")
        if path.is_file() and path != CONTENT_MANIFEST_PATH
    }
    recording_files = {
        path.resolve() for path in RECORDING_DIRECTORY.rglob("*") if path.is_file()
    }
    assert scenario_files == {path for path, kind in expected.items() if kind in {"scenario", "oracle", "fixture"}}
    assert recording_files == {
        path for path, kind in expected.items() if kind in {"recording", "recording_manifest"}
    }


def test_retained_corpus_contains_no_secret_fields_or_producer_visible_oracle(
    retained_corpus: _Artifacts,
) -> None:
    producer_documents: tuple[object, ...] = (
        retained_corpus.config,
        retained_corpus.timeline,
        *retained_corpus.scenarios,
        retained_corpus.recording_manifest,
    )
    secret_paths = [
        "/".join(path)
        for document in (*producer_documents, retained_corpus.oracle)
        for path, key, _ in _iter_named_values(document)
        if key.casefold() in FORBIDDEN_SECRET_KEYS
    ]
    assert not secret_paths, f"retained synthetic data contains secret-bearing fields: {secret_paths!r}"
    visible_label_paths = [
        "/".join(path)
        for document in producer_documents
        for path, key, _ in _iter_named_values(document)
        if key.casefold() in FORBIDDEN_PRODUCER_LABEL_KEYS
    ]
    assert not visible_label_paths, (
        f"synthetic oracle labels crossed into the Producer corpus: {visible_label_paths!r}"
    )
