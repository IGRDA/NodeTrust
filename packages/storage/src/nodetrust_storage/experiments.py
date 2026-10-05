"""Immutable public experiment lineage and single-axis comparison policy."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from types import MappingProxyType
from typing import Any, cast
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .repositories import apply_migrations as _apply_migrations


class ExperimentRegistry:
    """Keep comparison inputs immutable so attribution remains auditable."""

    def __init__(self) -> None:
        self._configs: dict[str, Mapping[str, object]] = {}
        self._lineages: dict[str, Mapping[str, object]] = {}

    def record(
        self,
        *,
        config: Mapping[str, object],
        run: Mapping[str, object],
        artifacts: Sequence[Mapping[str, object]],
        build_log: Mapping[str, object],
    ) -> None:
        run_id = run.get("run_id")
        config_id = config.get("config_id")
        if (
            not isinstance(run_id, str)
            or not run_id
            or not isinstance(config_id, str)
            or not config_id
        ):
            raise ValueError("run and config require immutable identifiers")
        if run.get("config_id") != config_id:
            raise ValueError("run config_id must match config")
        if run_id in self._lineages:
            raise ValueError("run lineage is immutable and already recorded")
        frozen_config = MappingProxyType(deepcopy(dict(config)))
        registered_config = self._configs.get(config_id)
        if registered_config is not None and registered_config != frozen_config:
            raise ValueError("config_id is immutable and cannot name different config content")
        if registered_config is None:
            self._configs[config_id] = frozen_config
        self._lineages[run_id] = MappingProxyType(
            {
                "config": frozen_config,
                "run": deepcopy(dict(run)),
                "artifacts": tuple(deepcopy(dict(item)) for item in artifacts),
                "build_log": deepcopy(dict(build_log)),
            }
        )

    def lineage(self, run_id: str) -> Mapping[str, object]:
        try:
            return self._lineages[run_id]
        except KeyError as error:
            raise ValueError("unknown run lineage") from error

    def compare(self, baseline_run_id: str, candidate_run_id: str) -> Mapping[str, object]:
        baseline, candidate = self.lineage(baseline_run_id), self.lineage(candidate_run_id)
        left, right = baseline["config"], candidate["config"]
        assert isinstance(left, Mapping) and isinstance(right, Mapping)
        changed = tuple(
            sorted(
                key
                for key in set(left) | set(right)
                if key != "config_id" and left.get(key) != right.get(key)
            )
        )
        if len(changed) != 1:
            raise ValueError("cannot attribute more than one axis change")
        return MappingProxyType(
            {"changed_axes": changed, "metric_deltas": {}, "accepted_fact_symmetric_difference": ()}
        )


class _PostgresExperimentRegistry:
    """Persist immutable experiment lineage without exposing a database handle."""

    __slots__ = ("_database_url", "_last_run_id")

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url
        self._last_run_id: UUID | None = None

    def register_config(self, config: Mapping[str, object]) -> None:
        content = _json_record(config, label="config")
        _config_id(content)
        self._commit_door("commit_experiment_config", content)

    def record_run(self, run: Mapping[str, object]) -> None:
        content = _json_record(run, label="run")
        run_id = _run_id(content)
        config_id = content.get("config_id")
        if not isinstance(config_id, str) or not config_id:
            raise ValueError("run config_id is required")
        self._commit_door("commit_experiment_run", content)
        self._last_run_id = run_id

    def record_artifact(self, artifact: Mapping[str, object]) -> None:
        content = _json_record(artifact, label="artifact")
        _run_id(content)
        self._commit_door("commit_experiment_artifact", content)

    def record_build_log(self, build_log: Mapping[str, object]) -> None:
        if self._last_run_id is None:
            raise ValueError("build log requires a recorded run")
        content = _json_record(build_log, label="build log")
        payload = {**content, "run_id": str(self._last_run_id)}
        self._commit_door("commit_experiment_build_log", payload)

    def _commit_door(self, door: str, payload: Mapping[str, object]) -> None:
        """Every write goes through its SECURITY DEFINER door; this class holds no table grant."""

        try:
            with self._connection() as connection:
                connection.execute("SET ROLE nodetrust_committer")
                connection.execute(
                    f"SELECT public.{door}(%s::jsonb)",  # noqa: S608 -- door name is a fixed literal, never caller input
                    (Jsonb(dict(payload)),),
                )
        except psycopg.Error as error:
            raise ValueError(str(error).strip()) from error

    def read_run_lineage(self, *, run_id: str) -> Mapping[str, object]:
        identifier = _run_id({"run_id": run_id})
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT run.content, config.content
                FROM public.experiment_runs AS run
                JOIN public.experiment_configs AS config ON config.config_id = run.config_id
                WHERE run.run_id = %s
                """,
                (identifier,),
            ).fetchone()
            if row is None:
                raise ValueError("unknown run lineage")
            artifacts = connection.execute(
                "SELECT content FROM public.experiment_artifacts WHERE run_id = %s ORDER BY artifact_id",
                (identifier,),
            ).fetchall()
            build_logs = connection.execute(
                "SELECT content FROM public.experiment_build_logs WHERE run_id = %s ORDER BY build_log_id",
                (identifier,),
            ).fetchall()
        if not isinstance(row[0], Mapping) or not isinstance(row[1], Mapping):
            raise RuntimeError("stored experiment lineage is invalid")
        return MappingProxyType(
            {
                "config": deepcopy(dict(row[1])),
                "run": deepcopy(dict(row[0])),
                "artifacts": _stored_records(artifacts, label="artifact"),
                "build_logs": _stored_records(build_logs, label="build log"),
            }
        )

    def _connection(self) -> psycopg.Connection[Any]:
        try:
            return psycopg.connect(self._database_url)
        except psycopg.Error:
            raise RuntimeError("experiment registry database is unavailable") from None


def create_postgres_experiment_registry(
    *, database_url: str, apply_migrations: bool = True
) -> _PostgresExperimentRegistry:
    """Create the durable, capability-minimal experiment-registry boundary."""

    if not isinstance(database_url, str) or not database_url:
        raise ValueError("database_url is required")
    if apply_migrations:
        _apply_migrations(database_url)
    return _PostgresExperimentRegistry(database_url)


def _config_id(config: Mapping[str, object]) -> str:
    value = config.get("config_id")
    if not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError("config_id must be a lowercase SHA-256 digest")
    return value


def _run_id(record: Mapping[str, object]) -> UUID:
    value = record.get("run_id")
    if not isinstance(value, str):
        raise ValueError("run_id is required")
    try:
        return UUID(value)
    except ValueError:
        raise ValueError("run_id must be a UUID") from None


def _json_record(record: Mapping[str, object], *, label: str) -> dict[str, object]:
    try:
        copied = deepcopy(dict(record))
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a JSON record") from None
    if not copied or any(not isinstance(key, str) for key in copied):
        raise ValueError(f"{label} must be a non-empty JSON record")
    return copied


def _stored_records(rows: Sequence[object], *, label: str) -> list[dict[str, object]]:
    result: list[dict[str, object]] = []
    for row in rows:
        try:
            content = cast(Sequence[object], row)[0]
        except (IndexError, TypeError):
            raise RuntimeError(f"stored experiment {label} is invalid") from None
        if not isinstance(content, Mapping):
            raise RuntimeError(f"stored experiment {label} is invalid")
        result.append(deepcopy(dict(content)))
    return result
