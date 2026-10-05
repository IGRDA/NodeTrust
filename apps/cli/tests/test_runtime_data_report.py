"""RuntimeServices.data_report: the loopback fetch and its config_hash identity check.

The CLI grammar layer (test_data_report.py) proves the command surface against a fake
service. This proves the real adapter: it fetches through the loopback API exactly as
`explain_fact` and `status` do, and refuses a report whose `config_hash` does not match
what the caller asked to address — the CLI is meant to make the earlier UUID/64-hex
addressing bug ("data_report.py:195") structurally unrepeatable.
"""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from nodetrust_cli.runtime import RuntimeCommandError, RuntimeServices

_SNAPSHOT_ID = "c" * 64
_CONFIG_HASH = "a" * 64


def _report(**overrides: object) -> dict[str, object]:
    value: dict[str, object] = {
        "document_type": "richness_report",
        "schema_version": "1.0.0",
        "report_id": "37b307a2-ff22-431d-82b3-d5c43974747a",
        "snapshot_id": _SNAPSHOT_ID,
        "dataset_version": "corpus-snapshot:abcdef0123456789",
        "config_hash": _CONFIG_HASH,
        "generated_at": "2026-09-11T00:00:00Z",
        "metrics": [],
        "violations": [],
        "ratchet_comparison": None,
    }
    value.update(overrides)
    return value


def test_data_report_fetches_the_snapshot_through_the_loopback_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []

    def fake_request(
        self: RuntimeServices, method: str, path: str, *, body: Mapping[str, object] | None = None
    ) -> Mapping[str, object]:
        calls.append((method, path))
        return _report()

    monkeypatch.setattr(RuntimeServices, "_request", fake_request)
    services = RuntimeServices()

    result = services.data_report(snapshot_id=_SNAPSHOT_ID, config_hash=_CONFIG_HASH)

    assert calls == [("GET", f"/corpus-snapshots/{_SNAPSHOT_ID}")]
    assert result["snapshot_id"] == _SNAPSHOT_ID
    assert result["config_hash"] == _CONFIG_HASH


def test_data_report_refuses_a_snapshot_whose_config_hash_does_not_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_request(
        self: RuntimeServices, method: str, path: str, *, body: Mapping[str, object] | None = None
    ) -> Mapping[str, object]:
        return _report(config_hash="d" * 64)

    monkeypatch.setattr(RuntimeServices, "_request", fake_request)
    services = RuntimeServices()

    with pytest.raises(RuntimeCommandError, match="snapshot not found"):
        services.data_report(snapshot_id=_SNAPSHOT_ID, config_hash=_CONFIG_HASH)
