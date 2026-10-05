"""Run and replay command delegation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, cast


class RunServices(Protocol):
    """Capabilities used by bounded run commands."""

    def run(self, *, entity_id: str, as_of: str) -> Mapping[str, object]: ...

    def replay(self, *, scenario_id: str, days: int) -> Mapping[str, object]: ...

    def status(self, *, run_id: str) -> Mapping[str, object]: ...


class ConfiguredReplayServices(Protocol):
    """Replay capability carrying the accepted immutable run configuration."""

    def replay(
        self,
        *,
        scenario_id: str,
        days: int,
        config: Mapping[str, object],
    ) -> Mapping[str, object]: ...


class FileReplayServices(Protocol):
    """Installed replay capability over caller-authorized immutable files."""

    def replay_from_files(
        self,
        *,
        scenario_id: str,
        days: int,
        config: Mapping[str, object],
        config_path: str,
    ) -> Mapping[str, object]: ...


def start_run(services: object, *, entity_id: str, as_of: str) -> Mapping[str, object]:
    """Start one bounded entity/day run."""

    return cast(RunServices, services).run(entity_id=entity_id, as_of=as_of)


def replay_scenario(
    services: object,
    *,
    scenario_id: str,
    days: int,
    config: Mapping[str, object] | None = None,
    config_path: str | None = None,
) -> Mapping[str, object]:
    """Replay a scenario for an explicit positive number of days."""

    if config is None:
        return cast(RunServices, services).replay(scenario_id=scenario_id, days=days)
    replay_from_files = getattr(services, "replay_from_files", None)
    if config_path is not None and callable(replay_from_files):
        return cast(FileReplayServices, services).replay_from_files(
            scenario_id=scenario_id,
            days=days,
            config=config,
            config_path=config_path,
        )
    return cast(ConfiguredReplayServices, services).replay(
        scenario_id=scenario_id,
        days=days,
        config=config,
    )


def run_status(services: object, *, run_id: str) -> Mapping[str, object]:
    """Read a run's recorded status and coverage."""

    return cast(RunServices, services).status(run_id=run_id)
