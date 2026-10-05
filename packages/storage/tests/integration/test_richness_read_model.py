"""T030 acceptance for the snapshot-scoped, non-composite richness read model."""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from typing import Any, Protocol, cast

import psycopg
import pytest
from psycopg import Connection, sql

JsonObject = dict[str, Any]

_UNUSED_DSN = "postgresql://unused.invalid/nodetrust"
_CONFIG_HASH = hashlib.sha256(b"T030 closed richness configuration").hexdigest()
_MANIFEST_DIGEST = hashlib.sha256(b"T030 one-document manifest").hexdigest()
_VALID_FROM_UNKNOWN = "The register did not publish an effective date."
_PERCENTAGE_UNKNOWN = "GLEIF publishes no ownership percentage."
_REQUIRED_FAMILIES = {
    "entity",
    "predicate",
    "source",
    "jurisdiction",
    "evidence",
    "time",
    "graph",
}
_FORBIDDEN_ROLLUPS = {
    "composite",
    "composite_score",
    "correctness",
    "grade",
    "overall_score",
    "score",
    "total_score",
    "weighted_average",
}

storage = importlib.import_module("nodetrust_storage")
generated = importlib.import_module("nodetrust_contracts")
corpus_fixture = cast(
    "_CorpusFixture",
    importlib.import_module("packages.storage.tests.integration.test_corpus_delta_door"),
)


class _ResultModel(Protocol):
    def model_dump(self, *, mode: str, by_alias: bool) -> dict[str, object]: ...


class _ReportModel(Protocol):
    def model_validate(self, value: object, *, from_attributes: bool) -> _ResultModel: ...


class _DescribeSnapshot(Protocol):
    def __call__(self, snapshot_id: str) -> object: ...


class _ReadPortFactory(Protocol):
    def __call__(
        self,
        dsn: str,
        *,
        connector: Callable[..., object],
    ) -> object: ...


class _CorpusFixture(Protocol):
    GLEIF_SOURCE: str
    PREDICATE: str
    RETAINED_BYTES: bytes

    def _version_id(self, payload: bytes) -> str: ...

    def _seeded(self) -> AbstractContextManager[str]: ...

    def _committer(self, database_url: str) -> AbstractContextManager[Connection[Any]]: ...

    def _call(
        self,
        connection: Connection[Any],
        door: str,
        payload: Mapping[str, object],
    ) -> Mapping[str, Any]: ...


def _factory() -> _ReadPortFactory:
    candidate = getattr(storage, "create_api_read_port", None)
    assert callable(candidate), "storage must publicly export create_api_read_port"
    return cast(_ReadPortFactory, candidate)


def _describe_operation(port: object) -> _DescribeSnapshot:
    candidate = getattr(port, "describe_snapshot", None)
    assert callable(candidate), (
        "the public storage read port must expose describe_snapshot(snapshot_id)"
    )
    return cast(_DescribeSnapshot, candidate)


def _never_connect(*_args: object, **_kwargs: object) -> object:
    raise AssertionError("discovering the public richness operation must remain lazy")


def _api_connector(dsn: str, **kwargs: object) -> Connection[Any]:
    connection = psycopg.connect(dsn, **cast(Any, kwargs))
    connection.execute(
        sql.SQL("SET SESSION AUTHORIZATION {} ").format(sql.Identifier("nodetrust_api"))
    )
    return connection


@contextmanager
def _closed_snapshot() -> Iterator[tuple[str, str]]:
    with corpus_fixture._seeded() as database_url:
        payload: JsonObject = {
            "predecessor_snapshot_id": None,
            "captured_at": "2026-09-10T10:00:00Z",
            "published_cutoff": "2026-09-10T08:00:00Z",
            "as_of": "2026-09-10T09:30:00Z",
            "manifest_digest": _MANIFEST_DIGEST,
            "config_hash": _CONFIG_HASH,
            "document_version_ids": [corpus_fixture._version_id(corpus_fixture.RETAINED_BYTES)],
            "source_outcomes": [
                {
                    "source_id": corpus_fixture.GLEIF_SOURCE,
                    "status": "completed",
                    "request_count": 1,
                    "byte_count": len(corpus_fixture.RETAINED_BYTES),
                }
            ],
        }
        with corpus_fixture._committer(database_url) as connection:
            committed = corpus_fixture._call(connection, "commit_corpus_snapshot", payload)
        snapshot_id = committed.get("snapshot_id")
        assert isinstance(snapshot_id, str) and len(snapshot_id) == 64
        yield database_url, snapshot_id


def _validated_payload(candidate: object) -> JsonObject:
    report_model = getattr(generated, "RichnessReport", None)
    assert isinstance(report_model, type), "generated CTR-040 RichnessReport is missing"
    validated = cast(_ReportModel, report_model).model_validate(
        candidate,
        from_attributes=True,
    )
    return cast(JsonObject, validated.model_dump(mode="json", by_alias=True))


def _metrics(report: Mapping[str, object]) -> tuple[JsonObject, ...]:
    raw_metrics = report.get("metrics")
    assert isinstance(raw_metrics, Sequence) and not isinstance(raw_metrics, (str, bytes))
    metrics = tuple(cast(JsonObject, metric) for metric in raw_metrics)
    assert metrics
    assert all(isinstance(metric, Mapping) for metric in metrics)
    return metrics


def _dimensions(metric: Mapping[str, object]) -> JsonObject:
    dimensions = metric.get("dimensions")
    assert isinstance(dimensions, Mapping)
    return dict(dimensions)


def _one_metric(metrics: Sequence[JsonObject], name: str) -> JsonObject:
    matches = [metric for metric in metrics if metric.get("name") == name]
    assert len(matches) == 1, f"expected exactly one {name!r} richness metric"
    return matches[0]


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _assert_no_quality_rollup(value: object) -> None:
    if isinstance(value, Mapping):
        for raw_key, nested in value.items():
            key = str(raw_key).strip().lower().replace("-", "_").replace(" ", "_")
            assert key not in _FORBIDDEN_ROLLUPS
            assert "composite" not in key
            assert "weighted_average" not in key
            _assert_no_quality_rollup(nested)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        for nested in value:
            _assert_no_quality_rollup(nested)


def test_public_read_port_exposes_a_lazy_closed_snapshot_description() -> None:
    port = _factory()(_UNUSED_DSN, connector=_never_connect)

    _describe_operation(port)


@pytest.mark.integration
def test_richness_is_snapshot_scoped_reasoned_tagged_and_non_composite() -> None:
    with _closed_snapshot() as (database_url, snapshot_id):
        port = _factory()(database_url, connector=_api_connector)
        describe_snapshot = _describe_operation(port)
        try:
            first = _validated_payload(describe_snapshot(snapshot_id))
            second = _validated_payload(describe_snapshot(snapshot_id))
        finally:
            close = getattr(port, "close", None)
            assert callable(close), "the DSN-owned read port must be explicitly closeable"
            close()

    assert _canonical(first) == _canonical(second)
    assert first["document_type"] == "richness_report"
    assert first["schema_version"] == "1.0.0"
    assert first["snapshot_id"] == snapshot_id
    assert first["config_hash"] == _CONFIG_HASH
    assert isinstance(first["dataset_version"], str) and first["dataset_version"]

    metrics = _metrics(first)
    dataset_version = first["dataset_version"]
    families: set[object] = set()
    for metric in metrics:
        dimensions = _dimensions(metric)
        families.add(dimensions.get("family"))
        assert metric["tier"] == "T0"
        assert metric["quadrant"] == "②"
        assert dimensions.get("dataset_version") == dataset_version
        assert dimensions.get("config_hash") == _CONFIG_HASH
    assert _REQUIRED_FAMILIES <= families

    assert _one_metric(metrics, "entity_count")["value"] == 2
    predicate_count = _one_metric(metrics, "predicate_fact_count")
    assert predicate_count["value"] == 1
    assert _dimensions(predicate_count).get("predicate") == corpus_fixture.PREDICATE
    source_count = _one_metric(metrics, "source_document_count")
    assert source_count["value"] == 1
    assert _dimensions(source_count).get("source_id") == corpus_fixture.GLEIF_SOURCE
    jurisdiction_count = _one_metric(metrics, "jurisdiction_document_count")
    assert jurisdiction_count["value"] == 1
    assert _dimensions(jurisdiction_count).get("jurisdiction") == "GLOBAL"
    assert _one_metric(metrics, "evidence_span_count")["value"] == 1
    assert _one_metric(metrics, "known_valid_from_count")["value"] == 0
    assert _one_metric(metrics, "graph_edge_count")["value"] == 1

    unknown_counts = {
        (dimensions.get("field"), dimensions.get("reason")): metric.get("value")
        for metric in metrics
        if metric.get("name") == "unknown_value_count"
        for dimensions in (_dimensions(metric),)
    }
    assert unknown_counts[("valid_from", _VALID_FROM_UNKNOWN)] == 1
    assert unknown_counts[("percentage", _PERCENTAGE_UNKNOWN)] == 1

    assert _one_metric(metrics, "evidence_presence_rate")["value"] == 1.0
    assert _one_metric(metrics, "provenance_completeness_rate")["value"] == 1.0
    assert _one_metric(metrics, "hallucinated_edge_count")["value"] == 0
    assert _one_metric(metrics, "false_retirement_count")["value"] == 0

    _assert_no_quality_rollup(first)
    for metric in metrics:
        name = str(metric["name"]).lower()
        assert "correctness" not in name
        assert "grade" not in name
        assert "composite" not in name
        assert "weighted_average" not in name
