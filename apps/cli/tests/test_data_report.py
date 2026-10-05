"""Command-level acceptance tests for the BEH-047 richness report surface."""

from __future__ import annotations

import io
import json
from collections.abc import Mapping, Sequence
from typing import Protocol, cast

import pytest
from nodetrust_cli import main as public_main

_SNAPSHOT_ID = "c" * 64
_CONFIG_HASH = "a" * 64


class _Main(Protocol):
    def __call__(
        self,
        argv: Sequence[str],
        *,
        services: object,
        stdout: io.StringIO,
        stderr: io.StringIO,
    ) -> int: ...


main = cast(_Main, public_main)


class _DataReportServices:
    def __init__(
        self,
        *,
        report: Mapping[str, object] | None = None,
        error: ValueError | None = None,
    ) -> None:
        self.report = report
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def data_report(
        self, *, snapshot_id: str, config_hash: str
    ) -> Mapping[str, object]:
        self.calls.append((snapshot_id, config_hash))
        if self.error is not None:
            raise self.error
        if self.report is None:
            raise AssertionError("test service has no configured report")
        return self.report


def _report() -> dict[str, object]:
    # Deliberately non-alphabetical insertion order proves that presentation order is
    # canonical rather than inherited from the service implementation.
    return {
        "violations": [],
        "schema_version": "1.0.0",
        "snapshot_id": _SNAPSHOT_ID,
        "report_id": "a894ff54-4f22-4472-92d1-c9c772f80734",
        "ratchet_comparison": None,
        "metrics": [
            {
                "value": 1.0,
                "unit": "ratio",
                "tier": "T0",
                "quadrant": "②",
                "name": "evidence_presence_rate",
                "dimensions": {"source": "all", "jurisdiction": "all"},
            }
        ],
        "generated_at": "2026-09-11T00:00:00Z",
        "document_type": "richness_report",
        "dataset_version": "gleif-edgar-ofac-v2",
        "config_hash": _CONFIG_HASH,
    }


def _invoke(
    argv: Sequence[str], services: _DataReportServices
) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    result = main(
        argv,
        services=services,
        stdout=stdout,
        stderr=stderr,
    )
    return result, stdout.getvalue(), stderr.getvalue()


def test_data_report_is_deterministic_canonical_json_with_exact_service_content() -> None:
    report = _report()
    services = _DataReportServices(report=report)
    argv = [
        "data",
        "report",
        "--snapshot-id",
        _SNAPSHOT_ID,
        "--config-hash",
        _CONFIG_HASH,
    ]

    first = _invoke(argv, services)
    second = _invoke(argv, services)

    expected_stdout = json.dumps(
        report, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ) + "\n"
    assert first == (0, expected_stdout, "")
    assert second == first
    assert json.loads(first[1]) == report
    assert services.calls == [
        (_SNAPSHOT_ID, _CONFIG_HASH),
        (_SNAPSHOT_ID, _CONFIG_HASH),
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ["data", "report"],
        ["data", "report", "unexpected"],
        [
            "data",
            "report",
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--config-hash",
            _CONFIG_HASH,
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--unknown-option",
            _SNAPSHOT_ID,
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            "",
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            "not-a-uuid",
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            "A" * 64,
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            "c" * 63,
            "--config-hash",
            _CONFIG_HASH,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--config-hash",
            "",
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--config-hash",
            "A" * 64,
        ],
        [
            "data",
            "report",
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--config-hash",
            "a" * 63,
        ],
    ],
)
def test_invalid_data_report_grammar_fails_before_service_resolution(
    argv: list[str],
) -> None:
    services = _DataReportServices(report=_report())

    exit_code, stdout, stderr = _invoke(argv, services)

    assert exit_code == 2
    assert stdout == ""
    assert stderr.strip()
    assert services.calls == []


def test_unknown_snapshot_preserves_the_existing_cli_error_boundary() -> None:
    services = _DataReportServices(error=ValueError("snapshot not found"))

    exit_code, stdout, stderr = _invoke(
        [
            "data",
            "report",
            "--snapshot-id",
            _SNAPSHOT_ID,
            "--config-hash",
            _CONFIG_HASH,
        ],
        services,
    )

    assert exit_code == 1
    assert stdout == ""
    assert stderr == "snapshot not found\n"
    assert services.calls == [(_SNAPSHOT_ID, _CONFIG_HASH)]
