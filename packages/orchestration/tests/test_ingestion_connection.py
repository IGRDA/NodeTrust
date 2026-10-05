from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from nodetrust_orchestration import atomic_json
from nodetrust_orchestration.ingestion_connection import ingestion_connection


@pytest.fixture
def connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "health").mkdir()
    for variable, name in (
        ("INGEST_CONFIG", "config.json"),
        ("UNSIGNED_MAILBOX", "unsigned"),
        ("COMMANDS", "commands"),
        ("RECEIPTS", "receipts"),
        ("CONNECTION_HEALTH", "health"),
    ):
        monkeypatch.setenv("NODETRUST_WORKBENCH_" + variable, str(tmp_path / name))
    atomic_json(tmp_path / "config.json", {"config_hash": "abc", "world_clock": {"mode": "live"}})
    for role in ("signer", "committer"):
        atomic_json(
            tmp_path / "health" / (role + ".json"),
            {
                "ready": True,
                "config_hash": "abc",
                "updated_at": datetime.now(UTC).isoformat(),
            },
        )
    return tmp_path


def test_configuration_alone_does_not_enable_writes(connection: Path) -> None:
    assert ingestion_connection()["ready"] is True
    (connection / "health/committer.json").unlink()
    assert ingestion_connection()["ready"] is False


@pytest.mark.parametrize(
    "health",
    [
        {"ready": False},
        {"config_hash": "another-batch"},
        {"updated_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()},
        {"updated_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat()},
        {"updated_at": "invalid"},
        {"updated_at": "2026-09-19T10:00:00"},
    ],
)
def test_unhealthy_or_mismatched_process_fails_closed(
    connection: Path, health: dict[str, object]
) -> None:
    atomic_json(
        connection / "health/signer.json",
        {
            "ready": True,
            "config_hash": "abc",
            "updated_at": datetime.now(UTC).isoformat(),
            **health,
        },
    )
    assert ingestion_connection()["ready"] is False


def test_replay_cannot_enable_live_ingestion(connection: Path) -> None:
    atomic_json(
        connection / "config.json", {"config_hash": "abc", "world_clock": {"mode": "replay"}}
    )
    assert ingestion_connection()["ready"] is False
