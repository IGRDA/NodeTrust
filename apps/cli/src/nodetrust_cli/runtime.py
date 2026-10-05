"""Closed production adapters for the installed operator command."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from time import monotonic_ns
from typing import Final, Protocol, TypeGuard, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

import nodetrust_evals
import nodetrust_storage
from nodetrust_graph_projection import create_neo4j_runtime, semantic_event_digest
from nodetrust_maintainer import run_daily_cycle
from nodetrust_simulation import (
    ReplayResult,
    ReplayTimelineResult,
    invoke_file_replay,
    invoke_file_timeline,
)

from .brain import PostgresDueRunPort, TraceFileDiagnosisPort
from .eval import assemble_artifact
from .recovery import RecoveryOperation, RecoveryRuntime, RecoveryRuntimeError

JsonObject = dict[str, object]
_DEFAULT_CONNECT_TIMEOUT: Final = 2.0
_DEFAULT_READ_TIMEOUT: Final = 10.0
_DEFAULT_MAX_RESPONSE_BYTES: Final = 4_194_304
_DEFAULT_SCORER_TIMEOUT: Final = 300.0
_GRAPH_DATABASE: Final = "neo4j"
_GRAPH_PROJECTION_NAME: Final = "nodetrust"
_GRAPH_OUTBOX_PAGE_SIZE: Final = 1_000
_GRAPH_URI_SCHEMES: Final = frozenset(
    {"bolt", "bolt+s", "bolt+ssc", "neo4j", "neo4j+s", "neo4j+ssc"}
)
_MAX_REPLAY_FILE_BYTES: Final = 67_108_864
_MAX_REPLAY_SCENARIO_ID_BYTES: Final = 128
_MAX_REPLAY_EXECUTION_ITEMS: Final = 10_000
_MAX_REPLAY_DAYS: Final = 10_000
_MAX_REPLAY_RECORDINGS: Final = 10_000
_REPLAY_DESCRIPTOR_FIELDS: Final = frozenset(
    {
        "run_input",
        "replay_of",
        "execution_order",
    }
)
_TIMELINE_DESCRIPTOR_FIELDS: Final = frozenset(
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
_TIMELINE_DAY_FIELDS: Final = frozenset({"simulated_date", "capture_run_id", "run_input"})
_RECOVERY_ENVIRONMENT_BY_OPERATION: Final[Mapping[RecoveryOperation, tuple[str, ...]]] = {
    "checkpoint": (
        "NODETRUST_RECOVERY_DATABASE_URL",
        "NODETRUST_RECOVERY_ARTIFACT_ROOT",
        "NODETRUST_GCS_RECOVERY_PROJECT",
        "NODETRUST_GCS_RECOVERY_BUCKET",
        "NODETRUST_RECOVERY_GRAPH_URI",
        "NODETRUST_RECOVERY_GRAPH_USERNAME",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD",
        "NODETRUST_RECOVERY_GRAPH_DATABASE",
        "NODETRUST_RECOVERY_GRAPH_PROJECTION",
    ),
    "resume": (
        "NODETRUST_RECOVERY_DATABASE_URL",
        "NODETRUST_RECOVERY_ARTIFACT_ROOT",
    ),
    "restore": (
        "NODETRUST_RECOVERY_DATABASE_URL",
        "NODETRUST_GCS_RECOVERY_PROJECT",
        "NODETRUST_GCS_RECOVERY_BUCKET",
        "NODETRUST_RESTORE_DATABASE_URL",
        "NODETRUST_RESTORE_ARTIFACT_ROOT",
        "NODETRUST_RECOVERY_GRAPH_URI",
        "NODETRUST_RECOVERY_GRAPH_USERNAME",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD",
        "NODETRUST_RECOVERY_GRAPH_DATABASE",
        "NODETRUST_RECOVERY_GRAPH_PROJECTION",
    ),
    "drill": (
        "NODETRUST_RECOVERY_DATABASE_URL",
        "NODETRUST_RECOVERY_ARTIFACT_ROOT",
        "NODETRUST_GCS_RECOVERY_PROJECT",
        "NODETRUST_GCS_RECOVERY_BUCKET",
        "NODETRUST_RECOVERY_GRAPH_URI",
        "NODETRUST_RECOVERY_GRAPH_USERNAME",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD",
        "NODETRUST_RECOVERY_GRAPH_DATABASE",
        "NODETRUST_RECOVERY_GRAPH_PROJECTION",
    ),
}
_PROJECTION_DRILL_ENVIRONMENT: Final = (
    "NODETRUST_RESTORE_DATABASE_URL",
    "NODETRUST_RESTORE_ARTIFACT_ROOT",
)
_DRILL_EXPECTED_SAFE_STATE: Final[Mapping[str, tuple[bool, bool]]] = {
    "after_claimset_publication": (False, False),
    "after_database_outbox_commit": (False, False),
    "during_archive_creation": (False, False),
    "during_second_medium_copy": (False, False),
    "after_manifest_publication": (True, False),
    "before_graph_projection_completion": (True, True),
}


class RuntimeCommandError(RuntimeError):
    """A content-safe failure from an operator-facing runtime adapter."""


@dataclass(frozen=True, slots=True)
class _TimelineInvocation:
    dates: tuple[date, ...]
    capture_run_ids: Mapping[date, UUID]
    execution_orders: Mapping[date, tuple[str, ...]]
    corpus_digest: str


class RuntimeServices:
    """Compose bounded HTTP, migration, and roster operations only when invoked."""

    def run(self, *, entity_id: str, as_of: str) -> Mapping[str, object]:
        return self._request(
            "POST",
            "/runs",
            body={
                "document_type": "PROFILE_REQUEST",
                "schema_version": "1.0.0",
                "entity_ref": entity_id,
                "as_of": f"{as_of}T00:00:00Z",
            },
        )

    def replay(
        self,
        *,
        scenario_id: str,
        days: int,
        config: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        del scenario_id, days, config
        raise RuntimeCommandError("file replay requires an explicit --config path")

    def replay_from_files(
        self,
        *,
        scenario_id: str,
        days: int,
        config: Mapping[str, object],
        config_path: str,
    ) -> Mapping[str, object]:
        """Invoke the public network-incapable replay composition from pinned files."""

        if isinstance(days, bool) or not 1 <= days <= _MAX_REPLAY_DAYS:
            raise RuntimeCommandError(f"replay days must be between 1 and {_MAX_REPLAY_DAYS}")
        safe_scenario_id = _safe_replay_scenario_id(scenario_id)
        maximum_bytes = _positive_int_environment(
            "NODETRUST_REPLAY_MAX_FILE_BYTES",
            _MAX_REPLAY_FILE_BYTES,
        )
        supplied_config_path = Path(config_path)
        retained_config = _load_json_file(
            supplied_config_path,
            max_bytes=maximum_bytes,
            label="replay config",
        )
        if retained_config != config:
            raise RuntimeCommandError("replay config changed after command validation")

        scenario_root = _bounded_replay_directory("NODETRUST_REPLAY_SCENARIO_ROOT")
        if days > 1:
            _validate_timeline_config_identity(retained_config)
            maximum_recordings = _positive_int_environment(
                "NODETRUST_REPLAY_MAX_RECORDINGS",
                _MAX_REPLAY_RECORDINGS,
            )
            if maximum_recordings > _MAX_REPLAY_RECORDINGS:
                raise RuntimeCommandError(
                    "NODETRUST_REPLAY_MAX_RECORDINGS exceeds the replay bound"
                )
            corpus_path = f"{safe_scenario_id}.timeline.json"
            descriptor = _load_json_file(
                scenario_root / corpus_path,
                max_bytes=maximum_bytes,
                label="replay timeline descriptor",
            )
            timeline = _validated_timeline_descriptor(
                descriptor,
                scenario_id=safe_scenario_id,
                config=retained_config,
                requested_days=days,
            )
            recordings_root = _bounded_replay_directory("NODETRUST_REPLAY_RECORDINGS_ROOT")
            checkpoints_root = _bounded_replay_directory("NODETRUST_REPLAY_CHECKPOINTS_ROOT")
            run_ids = _fresh_timeline_run_ids(
                timeline.dates,
                capture_run_ids=timeline.capture_run_ids,
            )
            timeline_result = invoke_file_timeline(
                corpus_root=scenario_root,
                corpus_path=corpus_path,
                recordings_root=recordings_root,
                checkpoints_root=checkpoints_root,
                run_ids=run_ids,
                execution_orders=timeline.execution_orders,
                max_days=days,
                max_recordings=maximum_recordings,
                max_file_bytes=maximum_bytes,
            )
            return _timeline_result_projection(
                timeline_result,
                timeline=timeline,
            )

        recordings_root = _bounded_replay_directory("NODETRUST_REPLAY_RECORDINGS_ROOT")
        scenario_path = f"{safe_scenario_id}.json"
        descriptor_path = f"{safe_scenario_id}.replay.json"
        _bounded_regular_file(scenario_root / scenario_path, max_bytes=maximum_bytes)
        descriptor = _load_json_file(
            scenario_root / descriptor_path,
            max_bytes=maximum_bytes,
            label="replay descriptor",
        )
        run_input, replay_of, execution_order = _validated_replay_descriptor(
            descriptor,
            scenario_id=safe_scenario_id,
            config=retained_config,
        )

        try:
            config_root = supplied_config_path.parent.resolve(strict=True)
        except OSError as error:
            raise RuntimeCommandError("replay config root is unavailable") from error
        replay_result = invoke_file_replay(
            run_input,
            config_root=config_root,
            config_path=supplied_config_path.name,
            scenario_root=scenario_root,
            scenario_path=scenario_path,
            recordings_root=recordings_root,
            run_id=uuid4(),
            replay_of=replay_of,
            execution_order=execution_order,
            max_file_bytes=maximum_bytes,
        )
        return _replay_result_projection(replay_result)

    def status(self, *, run_id: str) -> Mapping[str, object]:
        return self._request("GET", f"/runs/{quote(run_id, safe='')}")

    def explain_fact(self, *, fact_id: str) -> Mapping[str, object]:
        return self._request("GET", f"/facts/{quote(fact_id, safe='')}/explanation")

    def data_report(self, *, snapshot_id: str, config_hash: str) -> Mapping[str, object]:
        """Fetch one closed CTR-040 richness panel and confirm its identity matches the caller's."""

        report = self._request("GET", f"/corpus-snapshots/{quote(snapshot_id, safe='')}")
        if report.get("config_hash") != config_hash:
            raise RuntimeCommandError("snapshot not found")
        return report

    def export_audit(self, *, citation_chain_id: UUID) -> Mapping[str, object]:
        """Fetch exactly one closed audit chain from the loopback API."""

        return self._request(
            "GET",
            f"/citation-chains/{quote(str(citation_chain_id), safe='')}/audit-export",
        )

    def assemble_evaluation_artifact(
        self, *, run_id: str, output_path: str
    ) -> Mapping[str, object]:
        """Fetch exactly one completed public bundle and delegate local assembly."""

        snapshot = self._request(
            "GET",
            f"/runs/{quote(run_id, safe='')}/evaluation-artifact-input",
        )
        return assemble_artifact(snapshot, output_path=output_path)

    def rebuild_graph(self, *, from_event: int) -> Mapping[str, object]:
        if from_event != 0:
            raise RuntimeCommandError("graph rebuild must start at event zero")

        database_url = _projector_database_url(
            _required_environment("NODETRUST_PROJECTOR_DATABASE_URL")
        )
        graph_uri = _graph_endpoint(_required_environment("NODETRUST_GRAPH_ENDPOINT_ALLOWLIST"))
        graph_username = _required_environment("NODETRUST_GRAPH_USERNAME")
        graph_password = _required_environment("NODETRUST_GRAPH_PASSWORD")

        graph_runtime: _GraphProjectionRuntime | None = None
        try:
            storage_port = nodetrust_storage.create_projector_database_port(database_url)
            storage_port.probe()
            outbox = _StorageOutboxReader(storage_port)
            graph_runtime = create_neo4j_runtime(
                uri=graph_uri,
                username=graph_username,
                password=graph_password,
                database=_GRAPH_DATABASE,
                projection_name=_GRAPH_PROJECTION_NAME,
                outbox=outbox,
            )
            applied = graph_runtime.rebuild_from_event_zero()
            events = outbox.read_after(0)
            digest = semantic_event_digest(events)
            _verify_graph_rebuild(applied=applied, events=events, digest=digest)
        except Exception:
            if graph_runtime is not None:
                _close_graph_after_failure(graph_runtime)
            raise _graph_rebuild_failure() from None

        try:
            graph_runtime.close()
        except Exception:
            raise _graph_rebuild_failure() from None
        return {
            "events_applied": applied,
            "from_event_id": 0,
            "semantic_digest": digest,
            "status": "completed",
        }

    def migrate_database(self) -> Mapping[str, object]:
        database_url = _required_environment("NODETRUST_DATABASE_URL")
        report: object | None = None
        try:
            report = nodetrust_storage.apply_migrations(database_url)
        except nodetrust_storage.MigrationError:
            pass

        if not _is_current_migration_report(report):
            raise RuntimeCommandError("migration-refused")

        return {
            "status": "applied" if report.applied_versions else "current",
            "applied_versions": list(report.applied_versions),
            "existing_versions": list(report.existing_versions),
            "current": report.current,
        }

    def verify_mcp_roster(self) -> Mapping[str, object]:
        path = Path(_required_environment("NODETRUST_CAPABILITIES_PATH"))
        content = _bounded_regular_file(path, max_bytes=1_048_576)
        try:
            decoded: object = tomllib.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise RuntimeCommandError("capability manifest is not valid TOML") from error
        if not isinstance(decoded, dict):
            raise RuntimeCommandError("capability manifest must be a TOML table")
        root = cast(dict[str, object], decoded)
        mcp = root.get("mcp")
        if not isinstance(mcp, dict):
            raise RuntimeCommandError("capability manifest has no MCP policy")
        policy = cast(dict[str, object], mcp)
        allowlist = _string_list(policy.get("producer_server_allowlist"), "MCP allowlist")
        denylist = _string_list(policy.get("producer_server_denylist"), "MCP denylist")
        required_denials = {"opensanctions", "prelinked_sanctions_graph"}
        if (
            policy.get("source_port_required") is not True
            or policy.get("research_adapter_direct_access") is not False
            or not required_denials.issubset(denylist)
            or set(allowlist).intersection(denylist)
        ):
            raise RuntimeCommandError("MCP roster violates the Source-port deny policy")
        return {
            "status": "verified",
            "manifest_digest": f"sha256:{hashlib.sha256(content).hexdigest()}",
            "server_count": len(allowlist),
            "tool_count": 0,
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        base_url = _loopback_base_url(_required_environment("NODETRUST_API_BASE_URL"))
        connect_timeout = _positive_float_environment(
            "NODETRUST_HTTP_CONNECT_TIMEOUT_SECONDS",
            _DEFAULT_CONNECT_TIMEOUT,
        )
        read_timeout = _positive_float_environment(
            "NODETRUST_HTTP_READ_TIMEOUT_SECONDS",
            _DEFAULT_READ_TIMEOUT,
        )
        max_bytes = _positive_int_environment(
            "NODETRUST_HTTP_MAX_RESPONSE_BYTES",
            _DEFAULT_MAX_RESPONSE_BYTES,
        )
        encoded = None
        headers = {"Accept": "application/json"}
        if body is not None:
            encoded = json.dumps(body, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            f"{base_url}{path}",
            data=encoded,
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=min(connect_timeout, read_timeout)) as response:
                content = response.read(max_bytes + 1)
        except HTTPError as error:
            raise RuntimeCommandError(f"loopback API returned HTTP {error.code}") from error
        except (TimeoutError, URLError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
                raise RuntimeCommandError("HTTP request timed out") from error
            raise RuntimeCommandError("loopback API request failed") from error
        if len(content) > max_bytes:
            raise RuntimeCommandError("loopback API response exceeds the configured byte limit")
        try:
            parsed: object = json.loads(content)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RuntimeCommandError("loopback API response is not valid JSON") from error
        if not isinstance(parsed, dict) or not all(isinstance(key, str) for key in parsed):
            raise RuntimeCommandError("loopback API response must be one JSON object")
        return cast(dict[str, object], parsed)

    def brain_cycle(self, *, max_runs_per_cycle: int) -> Mapping[str, object]:
        """T063: real bounded maintainer cycle over Postgres due-runs and trace evidence."""

        database_url = _required_environment("NODETRUST_BRAIN_DATABASE_URL")
        trace_path = Path(_required_environment("NODETRUST_BRAIN_TRACE_PATH"))
        due_run_port = _CountingDueRunPort(PostgresDueRunPort(database_url=database_url))
        diagnosis_port = TraceFileDiagnosisPort(trace_path=trace_path)
        proposals = run_daily_cycle(
            due_run_port=due_run_port,
            diagnosis_port=diagnosis_port,
            as_of=datetime.now(timezone.utc),
            max_runs_per_cycle=max_runs_per_cycle,
        )
        return {
            "proposals": [dict(proposal) for proposal in proposals],
            "runs_examined": due_run_port.runs_examined,
            "state": "proposed" if proposals else "unchanged",
        }


class _CountingDueRunPort:
    """Records how many due runs the wrapped port actually returned, for the CLI's own report."""

    def __init__(self, delegate: PostgresDueRunPort) -> None:
        self._delegate = delegate
        self.runs_examined = 0

    def due_runs(self, *, as_of: datetime, limit: int) -> Sequence[Mapping[str, object]]:
        due = self._delegate.due_runs(as_of=as_of, limit=limit)
        self.runs_examined = len(due)
        return due


class RuntimeScorer:
    """Invoke the opaque scorer without reading or forwarding case-level data."""

    def score(self, *, run_artifact: str) -> Mapping[str, object]:
        executable = Path(_required_environment("NODETRUST_EVAL_SCORE_EXECUTABLE"))
        if (
            executable.is_symlink()
            or not executable.is_file()
            or not os.access(executable, os.X_OK)
        ):
            raise RuntimeCommandError("sealed score executable is not an executable regular file")
        timeout = _positive_float_environment(
            "NODETRUST_EVAL_SCORE_TIMEOUT_SECONDS",
            _DEFAULT_SCORER_TIMEOUT,
        )
        try:
            result = subprocess.run(
                (str(executable), run_artifact),
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeCommandError("sealed score invocation timed out") from error
        if result.returncode != 0:
            raise RuntimeCommandError(f"sealed score invocation exited {result.returncode}")
        # `nodetrust_evals.ingest_sealed_result` is the package's own strict, closed-shape
        # validator for exactly this untrusted subprocess boundary — schema_version/run_id/
        # dataset_version plus T3/① tagged, uniquely-named, finite-valued metrics and
        # non-negative failure-category counts, nothing else. A naive `json.loads` here (006-RH-027)
        # would trust arbitrary subprocess output; this rejects anything that isn't the exact
        # closed aggregate shape before it ever reaches the CLI's rendering layer.
        try:
            return dict(nodetrust_evals.ingest_sealed_result(result.stdout.encode("utf-8")))
        except nodetrust_evals.EvaluationContractError as error:
            raise RuntimeCommandError(f"sealed score output failed validation: {error}") from error


class _InjectedDrillFault(RuntimeError):
    """The configured drill boundary was observed exactly once."""


@dataclass(frozen=True)
class _ProjectionEvent:
    event_id: int
    event_type: str
    payload: Mapping[str, object]


class _ProjectorOutboxPort(Protocol):
    def probe(self) -> None: ...

    def read_outbox(
        self,
        *,
        after_event_id: int,
        limit: int,
        include_projected: bool = False,
    ) -> object: ...


class _GraphProjectionRuntime(Protocol):
    def rebuild_from_event_zero(self) -> int: ...

    def close(self) -> None: ...


class _StorageOutboxReader:
    """Adapt the public storage projector port to the graph outbox protocol."""

    def __init__(self, port: _ProjectorOutboxPort) -> None:
        self._port = port

    def read_after(self, event_id: int) -> Sequence[_ProjectionEvent]:
        cursor = event_id
        events: list[_ProjectionEvent] = []
        while True:
            batch_value = self._port.read_outbox(
                after_event_id=cursor,
                limit=_GRAPH_OUTBOX_PAGE_SIZE,
                include_projected=True,
            )
            batch = _validated_outbox_batch(batch_value, after_event_id=cursor)
            for record in batch:
                events.append(
                    _ProjectionEvent(
                        event_id=record.position,
                        event_type=record.event_type,
                        payload=record.payload,
                    )
                )
                cursor = record.position
            if len(batch) < _GRAPH_OUTBOX_PAGE_SIZE:
                return events


class _GraphRecoveryAdapter:
    """Rebuild one configured graph from a destination PostgreSQL outbox."""

    def __init__(self, configuration: Mapping[str, str]) -> None:
        self._configuration = configuration

    def rebuild_projection_from_event_zero(self, database_url: str) -> int:
        storage_outbox = nodetrust_storage.create_projector_database_port(database_url)
        outbox = _StorageOutboxReader(storage_outbox)
        runtime = create_neo4j_runtime(
            uri=self._configuration["NODETRUST_RECOVERY_GRAPH_URI"],
            username=self._configuration["NODETRUST_RECOVERY_GRAPH_USERNAME"],
            password=self._configuration["NODETRUST_RECOVERY_GRAPH_PASSWORD"],
            database=self._configuration["NODETRUST_RECOVERY_GRAPH_DATABASE"],
            projection_name=self._configuration["NODETRUST_RECOVERY_GRAPH_PROJECTION"],
            outbox=outbox,
        )
        try:
            applied = runtime.rebuild_from_event_zero()
        finally:
            runtime.close()
        if not isinstance(applied, int) or isinstance(applied, bool) or applied < 0:
            raise RecoveryRuntimeError(
                "RECOVERY_GRAPH_REBUILD_INVALID",
                "graph rebuild returned an invalid observation",
                next_action="inspect the configured graph capability and retry from event zero",
            )
        return applied

    def rebuild_from_event_zero(
        self,
        database_url: str,
        *,
        through_event_id: int,
    ) -> nodetrust_storage.GraphRecoveryMeasurement:
        if through_event_id < 0:
            raise RecoveryRuntimeError(
                "RECOVERY_GRAPH_RANGE_INVALID",
                "graph recovery received an invalid event range",
                next_action="verify the selected recovery manifest and retry",
            )
        self.rebuild_projection_from_event_zero(database_url)
        records = _read_outbox_through(database_url, through_event_id=through_event_id)
        return nodetrust_storage.GraphRecoveryMeasurement(
            start_event_id=0,
            through_event_id=through_event_id,
            semantic_digest=semantic_event_digest(records),
        )


class ProductionRecoveryRuntime:
    """Compose OPS-006 recovery solely from configured public package boundaries."""

    def __init__(
        self,
        *,
        operation: RecoveryOperation,
        configuration: Mapping[str, str],
        deferred_environment: Mapping[str, str],
    ) -> None:
        self._operation = operation
        self._configuration = dict(configuration)
        self._deferred_environment = {
            name: deferred_environment[name]
            for name in _PROJECTION_DRILL_ENVIRONMENT
            if name in deferred_environment
        }

    def checkpoint(self, *, run_id: str, config_hash: str) -> Mapping[str, object]:
        started_at = datetime.now(timezone.utc)
        started_ns = monotonic_ns()
        manager = self._manager()
        manifest = manager.create_checkpoint(run_id, config_hash)
        return _project_completed_manifest(
            manifest,
            started_at=started_at,
            elapsed_ms=_elapsed_ms(started_ns),
        )

    def resume(self, *, run_id: str) -> Mapping[str, object]:
        manager = self._manager()
        envelope = manager.resume_interrupted(run_id)
        return _project_resume_envelope(envelope, interrupted_run_id=run_id)

    def restore(self, *, graph_start_event_id: int) -> Mapping[str, object]:
        if graph_start_event_id != 0:
            raise RecoveryRuntimeError(
                "RECOVERY_GRAPH_START_INVALID",
                "recovery graph rebuild must start at event zero",
                next_action="retry the closed restore command",
            )
        started_at = datetime.now(timezone.utc)
        started_ns = monotonic_ns()
        manager = self._manager()
        manifest = manager.restore_latest(
            self._value("NODETRUST_RESTORE_DATABASE_URL"),
            self._value("NODETRUST_RESTORE_ARTIFACT_ROOT"),
            self._destination_graph_rebuilder(graph_start_event_id),
        )
        return _project_completed_manifest(
            manifest,
            started_at=started_at,
            elapsed_ms=_elapsed_ms(started_ns),
        )

    def drill(
        self,
        *,
        run_id: str,
        config_hash: str,
        fault: str,
        graph_start_event_id: int | None = None,
    ) -> Mapping[str, object]:
        if fault not in _DRILL_EXPECTED_SAFE_STATE:
            raise RecoveryRuntimeError(
                "RECOVERY_DRILL_FAULT_INVALID",
                "recovery drill received an invalid fault boundary",
                next_action="retry with one documented drill boundary",
            )
        if (fault == "before_graph_projection_completion") != (graph_start_event_id == 0):
            raise RecoveryRuntimeError(
                "RECOVERY_GRAPH_START_INVALID",
                "projection recovery drill must start at event zero",
                next_action="retry the closed recovery drill command",
            )
        if fault == "before_graph_projection_completion":
            self._resolve_projection_destination()

        started = datetime.now(timezone.utc)
        fired = False

        def inject(boundary: str) -> None:
            nonlocal fired
            if boundary == fault and not fired:
                fired = True
                raise _InjectedDrillFault

        injected_manager = self._manager(fault_injector=inject)
        try:
            if fault == "after_claimset_publication":
                injected_manager.resume_interrupted(run_id)
            elif fault == "before_graph_projection_completion":
                injected_manager.restore_latest(
                    self._value("NODETRUST_RESTORE_DATABASE_URL"),
                    self._value("NODETRUST_RESTORE_ARTIFACT_ROOT"),
                    self._destination_graph_rebuilder(0, before_rebuild=inject),
                )
            else:
                injected_manager.create_checkpoint(run_id, config_hash)
        except Exception as error:
            if not fired or not _contains_injected_drill_fault(error):
                raise
        if not fired:
            raise RecoveryRuntimeError(
                "RECOVERY_DRILL_BOUNDARY_NOT_OBSERVED",
                "the configured recovery drill boundary was not observed",
                next_action="verify the recovery boundary implementation before retrying",
            )

        observed = injected_manager.observe_safe_state(run_id)
        if not isinstance(observed, nodetrust_storage.RecoverySafeState):
            raise RecoveryRuntimeError(
                "RECOVERY_DRILL_SAFE_STATE_INVALID",
                "the recovery boundary returned an invalid safe-state observation",
                next_action="verify the recovery boundary version before retrying",
            )
        observed_state = (
            observed.checkpoint_selectable,
            observed.run_completed,
        )
        if observed_state != _DRILL_EXPECTED_SAFE_STATE[fault]:
            raise RecoveryRuntimeError(
                "RECOVERY_DRILL_SAFE_STATE_MISMATCH",
                "the observed recovery state does not match the selected boundary",
                next_action="inspect authoritative recovery state before retrying",
                actionable_options=(
                    "do not execute a recovery action against contradictory state",
                ),
            )

        action = _drill_recovery_action(fault)
        if action == "resume_replay":
            replay = self._manager().resume_interrupted(run_id)
            replay_result = _project_resume_envelope(
                replay,
                interrupted_run_id=run_id,
            )
            _verify_resume_recovery(replay_result, interrupted_run_id=run_id)
            measurement = _unavailable_drill_measurement(
                fault,
                started_at=started,
            )
        elif action == "rebuild_graph_from_event_zero":
            retried = self._manager().restore_latest(
                self._value("NODETRUST_RESTORE_DATABASE_URL"),
                self._value("NODETRUST_RESTORE_ARTIFACT_ROOT"),
                self._destination_graph_rebuilder(0),
            )
            projected = _project_completed_manifest(
                retried,
                started_at=started,
                elapsed_ms=_elapsed_since(started),
            )
            measurement = _result_measurement(projected)
        else:
            retried = self._manager().create_checkpoint(run_id, config_hash)
            projected = _project_completed_manifest(
                retried,
                started_at=started,
                elapsed_ms=_elapsed_since(started),
            )
            measurement = (
                _result_measurement(projected)
                if fault == "after_manifest_publication"
                else _unavailable_drill_measurement(
                    fault,
                    started_at=started,
                )
            )

        return {
            "run_id": run_id,
            "fault": fault,
            "outcome": "passed",
            "recovery_action": action,
            "checkpoint_selectable_after_fault": observed.checkpoint_selectable,
            "run_completed_after_fault": observed.run_completed,
            "retry_succeeded": True,
            "measurement": measurement,
        }

    def _manager(
        self,
        *,
        fault_injector: Callable[[str], None] | None = None,
    ) -> nodetrust_storage.RecoveryManager:
        if "NODETRUST_RECOVERY_ARTIFACT_ROOT" in self._configuration:
            artifact_root = self._configuration["NODETRUST_RECOVERY_ARTIFACT_ROOT"]
        else:
            artifact_root = self._value("NODETRUST_RESTORE_ARTIFACT_ROOT")
        graph_recovery = (
            _GraphRecoveryAdapter(self._configuration)
            if "NODETRUST_RECOVERY_GRAPH_URI" in self._configuration
            else None
        )
        gcs_object_store = (
            nodetrust_storage.GoogleCloudStorageObjectStore.from_application_default_credentials(
                self._value("NODETRUST_GCS_RECOVERY_BUCKET"),
                project=self._value("NODETRUST_GCS_RECOVERY_PROJECT"),
            )
        )
        return nodetrust_storage.RecoveryManager(
            self._value("NODETRUST_RECOVERY_DATABASE_URL"),
            artifact_root,
            recovery_root=None,
            fault_injector=fault_injector,
            graph_recovery=graph_recovery,
            gcs_recovery_store=nodetrust_storage.GcsRecoveryPublisher(gcs_object_store),
            gcs_target={
                "project_id": self._value("NODETRUST_GCS_RECOVERY_PROJECT"),
                "bucket_name": self._value("NODETRUST_GCS_RECOVERY_BUCKET"),
            },
        )

    def _destination_graph_rebuilder(
        self,
        expected_start: int,
        *,
        before_rebuild: Callable[[str], None] | None = None,
    ) -> Callable[[int, int], nodetrust_storage.GraphRecoveryMeasurement]:
        adapter = _GraphRecoveryAdapter(self._configuration)
        database_url = self._value("NODETRUST_RESTORE_DATABASE_URL")

        def rebuild(
            start_event_id: int,
            through_event_id: int,
        ) -> nodetrust_storage.GraphRecoveryMeasurement:
            if start_event_id != expected_start or start_event_id != 0:
                raise RecoveryRuntimeError(
                    "RECOVERY_GRAPH_START_INVALID",
                    "recovery graph rebuild must start at event zero",
                    next_action="inspect the recovery boundary and retry restore",
                )
            if before_rebuild is not None:
                before_rebuild("before_graph_projection_completion")
            return adapter.rebuild_from_event_zero(
                database_url,
                through_event_id=through_event_id,
            )

        return rebuild

    def _resolve_projection_destination(self) -> None:
        for name in _PROJECTION_DRILL_ENVIRONMENT:
            self._configuration[name] = _required_recovery_environment(
                self._deferred_environment,
                name,
                operation=self._operation,
            )

    def _value(self, name: str) -> str:
        try:
            return self._configuration[name]
        except KeyError as error:
            raise RecoveryRuntimeError(
                "RECOVERY_CONFIGURATION_MISSING",
                f"{name} is required for recovery {self._operation}",
                next_action=f"configure {name} and retry recovery {self._operation}",
            ) from error


def create_recovery_runtime(
    *,
    operation: RecoveryOperation,
    environment: Mapping[str, str],
) -> RecoveryRuntime:
    """Resolve only the configuration required by a validated recovery operation."""

    required = list(_RECOVERY_ENVIRONMENT_BY_OPERATION[operation])
    configuration = {
        name: _required_recovery_environment(environment, name, operation=operation)
        for name in required
    }
    return ProductionRecoveryRuntime(
        operation=operation,
        configuration=configuration,
        deferred_environment=environment,
    )


def _required_recovery_environment(
    environment: Mapping[str, str],
    name: str,
    *,
    operation: RecoveryOperation,
) -> str:
    value = environment.get(name)
    if value is None or not value.strip():
        raise RecoveryRuntimeError(
            "RECOVERY_CONFIGURATION_MISSING",
            f"{name} is required for recovery {operation}",
            next_action=f"configure {name} and retry recovery {operation}",
            actionable_options=(f"provide {name} through the configured local environment",),
        )
    return value


def _read_outbox_through(
    database_url: str,
    *,
    through_event_id: int,
) -> Sequence[_ProjectionEvent]:
    port = nodetrust_storage.create_projector_database_port(database_url)
    events = _StorageOutboxReader(port).read_after(0)
    if through_event_id == 0:
        if events:
            raise _graph_source_range_invalid()
        return ()
    if not events or events[-1].event_id != through_event_id:
        raise RecoveryRuntimeError(
            "RECOVERY_GRAPH_SOURCE_INCOMPLETE",
            "the restored outbox ended before the checkpoint high-water mark",
            next_action="verify the restored database and retry graph recovery",
        )
    if any(event.event_id > through_event_id for event in events):
        raise _graph_source_range_invalid()
    return events


def _validated_outbox_batch(
    value: object,
    *,
    after_event_id: int,
) -> list[nodetrust_storage.OutboxRecord]:
    if not isinstance(value, (list, tuple)) or not all(
        isinstance(record, nodetrust_storage.OutboxRecord) for record in value
    ):
        raise RecoveryRuntimeError(
            "RECOVERY_GRAPH_SOURCE_INVALID",
            "the restored outbox returned an invalid event observation",
            next_action="verify the restored database schema and retry graph recovery",
        )
    batch = list(value)
    cursor = after_event_id
    for record in batch:
        if record.position <= cursor:
            raise _graph_source_range_invalid()
        cursor = record.position
    return batch


def _graph_source_range_invalid() -> RecoveryRuntimeError:
    return RecoveryRuntimeError(
        "RECOVERY_GRAPH_SOURCE_INVALID",
        "the restored outbox does not match the checkpoint event range",
        next_action="verify the selected checkpoint and restored database",
    )


def _project_completed_manifest(
    manifest: Mapping[str, object],
    *,
    started_at: datetime,
    elapsed_ms: int,
) -> dict[str, object]:
    archive = _result_mapping(manifest, "archive")
    artifact_root = _result_mapping(manifest, "artifact_root")
    deletion_control = _result_mapping(manifest, "deletion_control")
    restore_verification = _result_mapping(manifest, "restore_verification")
    graph_rebuild = _result_mapping(restore_verification, "graph_rebuild")
    publication = _result_mapping(manifest, "publication")
    failure_domain = _result_mapping(manifest, "failure_domain")
    if _result_value(failure_domain, "kind") != "gcs_primary_recovery":
        raise RecoveryRuntimeError(
            "RECOVERY_TARGET_INVALID",
            "the completed recovery proof does not name the approved GCS target",
            next_action="verify the configured GCS recovery target and retry",
            actionable_options=("verify the closed GCS recovery manifest",),
        )

    finished_at = datetime.now(timezone.utc)
    return {
        "run_id": _result_value(manifest, "run_id"),
        "checkpoint_id": _result_value(manifest, "checkpoint_id"),
        "run_state": "completed",
        "measurement": {
            "archive_digest": _result_value(archive, "digest"),
            "artifact_root_digest": _result_value(artifact_root, "root_digest"),
            "deletion_catalog_digest": _result_value(
                deletion_control,
                "deletion_catalog_digest",
            ),
            "elapsed_ms": elapsed_ms,
            "fact_evidence_digests_verified": _result_value(
                restore_verification,
                "fact_evidence_digests_verified",
            ),
            "finished_at": _utc_json_timestamp(finished_at),
            "graph_semantic_equality_verified": _result_value(
                graph_rebuild,
                "semantic_equality_verified",
            ),
            "graph_start_event_id": _result_value(graph_rebuild, "start_event_id"),
            "graph_through_event_id": _result_value(graph_rebuild, "through_event_id"),
            "manifest_digest": _result_value(publication, "manifest_digest"),
            "outbox_high_water_mark": _result_value(
                manifest,
                "outbox_high_water_mark",
            ),
            "quadrant": "②",
            "started_at": _utc_json_timestamp(started_at),
            "tier": "T0",
            "unavailable_reason": None,
        },
    }


def _project_resume_envelope(
    envelope: Mapping[str, object],
    *,
    interrupted_run_id: str,
) -> dict[str, object]:
    predecessor = _result_value(envelope, "predecessor_run_id")
    if predecessor != interrupted_run_id:
        raise RecoveryRuntimeError(
            "RECOVERY_REPLAY_PREDECESSOR_INVALID",
            "the recovery replay does not identify the interrupted run",
            next_action="inspect the interrupted run and retry recovery resume",
        )
    state = _result_mapping(envelope, "state")
    execution = _result_mapping(envelope, "execution")
    return {
        "interrupted_run_id": interrupted_run_id,
        "replay_run_id": _result_value(envelope, "run_id"),
        "attempt_number": _result_value(envelope, "attempt_number"),
        "state": _result_value(state, "state"),
        "execution_mode": _result_value(execution, "mode"),
    }


def _result_mapping(
    container: Mapping[str, object],
    name: str,
) -> Mapping[str, object]:
    value = _result_value(container, name)
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise _manager_result_invalid()
    return cast(Mapping[str, object], value)


def _result_value(container: Mapping[str, object], name: str) -> object:
    try:
        return container[name]
    except KeyError as error:
        raise _manager_result_invalid() from error


def _manager_result_invalid() -> RecoveryRuntimeError:
    return RecoveryRuntimeError(
        "RECOVERY_RESULT_INVALID",
        "the recovery boundary returned an invalid observation",
        next_action="verify the recovery boundary version and retry",
    )


def _drill_recovery_action(fault: str) -> str:
    if fault == "after_claimset_publication":
        return "resume_replay"
    if fault == "after_manifest_publication":
        return "reverify_checkpoint"
    if fault == "before_graph_projection_completion":
        return "rebuild_graph_from_event_zero"
    if fault in {
        "after_database_outbox_commit",
        "during_archive_creation",
        "during_second_medium_copy",
    }:
        return "retry_checkpoint"
    raise RecoveryRuntimeError(
        "RECOVERY_DRILL_FAULT_INVALID",
        "recovery drill received an invalid fault boundary",
        next_action="retry with one documented drill boundary",
    )


def _contains_injected_drill_fault(error: BaseException) -> bool:
    """Recognize the configured fault even when a boundary wraps it."""

    current: BaseException | None = error
    visited: set[int] = set()
    while current is not None and id(current) not in visited:
        if isinstance(current, _InjectedDrillFault):
            return True
        visited.add(id(current))
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return False


def _verify_resume_recovery(
    result: Mapping[str, object],
    *,
    interrupted_run_id: str,
) -> None:
    """Accept replay recovery only after its closed postconditions are observed."""

    replay_run_id = result.get("replay_run_id")
    attempt_number = result.get("attempt_number")
    try:
        canonical_replay_run_id = str(UUID(str(replay_run_id)))
    except (TypeError, ValueError, AttributeError) as error:
        raise _resume_recovery_postcondition_invalid() from error
    if (
        set(result)
        != {
            "interrupted_run_id",
            "replay_run_id",
            "attempt_number",
            "state",
            "execution_mode",
        }
        or result.get("interrupted_run_id") != interrupted_run_id
        or not isinstance(replay_run_id, str)
        or canonical_replay_run_id != replay_run_id
        or replay_run_id == interrupted_run_id
        or isinstance(attempt_number, bool)
        or not isinstance(attempt_number, int)
        or attempt_number < 1
        or result.get("state") != "planned"
        or result.get("execution_mode") != "replay"
    ):
        raise _resume_recovery_postcondition_invalid()


def _resume_recovery_postcondition_invalid() -> RecoveryRuntimeError:
    return RecoveryRuntimeError(
        "RECOVERY_REPLAY_POSTCONDITION_INVALID",
        "the replay recovery action did not verify its closed postconditions",
        next_action="inspect the interrupted run before retrying recovery",
    )


def _unavailable_drill_measurement(
    fault: str,
    *,
    started_at: datetime,
) -> dict[str, object]:
    """Report only observations available at a pre-manifest fault boundary."""

    finished_at = datetime.now(timezone.utc)
    return {
        "archive_digest": None,
        "artifact_root_digest": None,
        "deletion_catalog_digest": None,
        "elapsed_ms": _elapsed_since(started_at),
        "fact_evidence_digests_verified": None,
        "finished_at": _utc_json_timestamp(finished_at),
        "graph_semantic_equality_verified": None,
        "graph_start_event_id": None,
        "graph_through_event_id": None,
        "manifest_digest": None,
        "outbox_high_water_mark": None,
        "quadrant": "②",
        "started_at": _utc_json_timestamp(started_at),
        "tier": "T0",
        "unavailable_reason": fault,
    }


def _result_measurement(result: Mapping[str, object]) -> dict[str, object]:
    measurement = result.get("measurement")
    if not isinstance(measurement, Mapping) or not all(isinstance(key, str) for key in measurement):
        raise RecoveryRuntimeError(
            "RECOVERY_MEASUREMENT_MISSING",
            "the recovery retry did not return a measurement",
            next_action="inspect the recovery boundary and retry the drill",
        )
    return dict(cast(Mapping[str, object], measurement))


def _utc_json_timestamp(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace(
            "+00:00",
            "Z",
        )
    )


def _elapsed_ms(started_ns: int) -> int:
    return max(0, (monotonic_ns() - started_ns) // 1_000_000)


def _elapsed_since(started_at: datetime) -> int:
    return max(
        0,
        int((datetime.now(timezone.utc) - started_at).total_seconds() * 1_000),
    )


def _duplicate_free_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise RuntimeCommandError("JSON objects must not contain duplicate keys")
        value[key] = item
    return value


def _reject_non_json_number(_value: str) -> object:
    raise RuntimeCommandError("JSON numbers must be finite")


def _load_json_file(path: Path, *, max_bytes: int, label: str) -> dict[str, object]:
    content = _bounded_regular_file(path, max_bytes=max_bytes)
    try:
        parsed: object = json.loads(
            content,
            object_pairs_hook=_duplicate_free_object,
            parse_constant=_reject_non_json_number,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeCommandError(f"{label} is not valid JSON") from error
    if not isinstance(parsed, dict) or not all(isinstance(key, str) for key in parsed):
        raise RuntimeCommandError(f"{label} must be one JSON object")
    return cast(dict[str, object], parsed)


def load_config(path_value: str) -> Mapping[str, object]:
    """Load one bounded, regular JSON run configuration."""

    return _load_json_file(
        Path(path_value),
        max_bytes=4_194_304,
        label="replay config",
    )


def _safe_replay_scenario_id(value: str) -> str:
    if (
        not value
        or not value.isascii()
        or len(value.encode("ascii")) > _MAX_REPLAY_SCENARIO_ID_BYTES
        or value in {".", ".."}
        or not value[0].isalnum()
        or any(not (character.isalnum() or character in {"-", "_", "."}) for character in value)
    ):
        raise RuntimeCommandError("scenario identifier is not a bounded file identifier")
    return value


def _bounded_replay_directory(environment_name: str) -> Path:
    path = Path(_required_environment(environment_name))
    try:
        if path.is_symlink() or not path.is_dir():
            raise RuntimeCommandError("configured replay root must be a regular directory")
        return path.resolve(strict=True)
    except OSError as error:
        raise RuntimeCommandError("configured replay root is unavailable") from error


def _validated_replay_descriptor(
    descriptor: Mapping[str, object],
    *,
    scenario_id: str,
    config: Mapping[str, object],
) -> tuple[Mapping[str, object], UUID, tuple[str, ...]]:
    if set(descriptor) != _REPLAY_DESCRIPTOR_FIELDS:
        raise RuntimeCommandError("replay descriptor must be a closed object")

    raw_input = descriptor.get("run_input")
    if not isinstance(raw_input, dict) or not all(isinstance(key, str) for key in raw_input):
        raise RuntimeCommandError("replay descriptor run_input must be one JSON object")
    run_input = cast(dict[str, object], raw_input)
    typed_input = run_input.get("typed_input")
    if not isinstance(typed_input, Mapping) or typed_input.get("scenario_id") != scenario_id:
        raise RuntimeCommandError("replay descriptor does not name the requested scenario")
    input_config = run_input.get("config")
    if not isinstance(input_config, Mapping) or dict(input_config) != dict(config):
        raise RuntimeCommandError("replay descriptor does not name the selected config")
    if run_input.get("config_hash") != config.get("config_hash"):
        raise RuntimeCommandError("replay descriptor config identity differs")

    raw_replay_of = descriptor.get("replay_of")
    if not isinstance(raw_replay_of, str):
        raise RuntimeCommandError("replay descriptor lineage must be a UUID")
    try:
        replay_of = UUID(raw_replay_of)
    except ValueError as error:
        raise RuntimeCommandError("replay descriptor lineage must be a UUID") from error

    raw_order = descriptor.get("execution_order")
    if not isinstance(raw_order, list) or not 1 <= len(raw_order) <= _MAX_REPLAY_EXECUTION_ITEMS:
        raise RuntimeCommandError("replay execution order must be a bounded list")
    if any(not isinstance(item, str) or not item.strip() for item in raw_order):
        raise RuntimeCommandError("replay execution order contains an invalid request identifier")
    execution_order = tuple(cast(list[str], raw_order))
    if len(execution_order) != len(set(execution_order)):
        raise RuntimeCommandError("replay execution order contains duplicates")

    raw_requests = run_input.get("requests")
    if (
        not isinstance(raw_requests, list)
        or not 1 <= len(raw_requests) <= _MAX_REPLAY_EXECUTION_ITEMS
    ):
        raise RuntimeCommandError("replay run_input requests must be a bounded list")
    request_ids: list[str] = []
    for request in raw_requests:
        if not isinstance(request, Mapping):
            raise RuntimeCommandError("replay run_input contains an invalid request")
        request_id = request.get("request_id")
        if not isinstance(request_id, str) or not request_id.strip():
            raise RuntimeCommandError("replay run_input contains an invalid request identifier")
        request_ids.append(request_id)
    if (
        len(request_ids) != len(set(request_ids))
        or len(execution_order) != len(request_ids)
        or set(execution_order) != set(request_ids)
    ):
        raise RuntimeCommandError("replay execution order does not match the run_input requests")
    return run_input, replay_of, execution_order


def _validated_timeline_descriptor(
    descriptor: Mapping[str, object],
    *,
    scenario_id: str,
    config: Mapping[str, object],
    requested_days: int,
) -> _TimelineInvocation:
    if set(descriptor) != _TIMELINE_DESCRIPTOR_FIELDS:
        raise RuntimeCommandError("replay timeline descriptor must be a closed object")
    if descriptor.get("schema_version") != "1.0.0":
        raise RuntimeCommandError("replay timeline descriptor version is unsupported")
    _canonical_replay_uuid(descriptor.get("corpus_id"), label="timeline corpus_id")
    _canonical_replay_timestamp(
        descriptor.get("captured_at"),
        label="timeline captured_at",
    )
    corpus_digest = _replay_sha256_identity(
        descriptor.get("corpus_digest"),
        label="timeline corpus_digest",
    )
    _replay_sha256_identity(
        descriptor.get("recording_manifest_sha256"),
        label="timeline recording_manifest_sha256",
    )

    raw_day_count = descriptor.get("day_count")
    if isinstance(raw_day_count, bool) or not isinstance(raw_day_count, int):
        raise RuntimeCommandError("replay timeline day_count must be an integer")
    raw_days = descriptor.get("days")
    if not isinstance(raw_days, list):
        raise RuntimeCommandError("replay timeline days must be a bounded list")
    if raw_day_count != requested_days or len(raw_days) != requested_days:
        raise RuntimeCommandError("replay timeline day count must match --days")

    start_date = _canonical_replay_date(
        descriptor.get("start_date"),
        label="timeline start_date",
    )
    end_date = _canonical_replay_date(
        descriptor.get("end_date"),
        label="timeline end_date",
    )
    capture_run_ids: dict[date, UUID] = {}
    execution_orders: dict[date, tuple[str, ...]] = {}
    for index, raw_day in enumerate(raw_days):
        if not isinstance(raw_day, Mapping) or not all(isinstance(key, str) for key in raw_day):
            raise RuntimeCommandError("every replay timeline day must be an object")
        day = cast(Mapping[str, object], raw_day)
        if set(day) != _TIMELINE_DAY_FIELDS:
            raise RuntimeCommandError("every replay timeline day must be a closed object")
        simulated_date = _canonical_replay_date(
            day.get("simulated_date"),
            label=f"timeline days[{index}].simulated_date",
        )
        if simulated_date in capture_run_ids:
            raise RuntimeCommandError("replay timeline dates must be unique")
        capture_run_id = _canonical_replay_uuid(
            day.get("capture_run_id"),
            label=f"timeline days[{index}].capture_run_id",
        )
        raw_input = day.get("run_input")
        if not isinstance(raw_input, Mapping) or not all(isinstance(key, str) for key in raw_input):
            raise RuntimeCommandError("replay timeline run_input must be one JSON object")
        run_input = cast(Mapping[str, object], raw_input)
        typed_input = run_input.get("typed_input")
        if (
            not isinstance(typed_input, Mapping)
            or typed_input.get("scenario_id") != scenario_id
            or typed_input.get("simulated_date") != simulated_date.isoformat()
        ):
            raise RuntimeCommandError("replay timeline day does not match its typed simulated date")
        execution_order = _validated_timeline_run_input(
            run_input,
            scenario_id=scenario_id,
            simulated_date=simulated_date,
            config=config,
        )
        capture_run_ids[simulated_date] = capture_run_id
        execution_orders[simulated_date] = execution_order

    dates = tuple(sorted(capture_run_ids))
    if len(set(capture_run_ids.values())) != len(capture_run_ids):
        raise RuntimeCommandError("replay timeline capture identities must be distinct")
    if any(
        simulated_date != dates[0] + timedelta(days=index)
        for index, simulated_date in enumerate(dates)
    ):
        raise RuntimeCommandError("replay timeline dates must be consecutive")
    if dates[0] != start_date or dates[-1] != end_date:
        raise RuntimeCommandError("replay timeline date bounds must match its days")
    return _TimelineInvocation(
        dates=dates,
        capture_run_ids=capture_run_ids,
        execution_orders=execution_orders,
        corpus_digest=corpus_digest,
    )


def _validated_timeline_run_input(
    run_input: Mapping[str, object],
    *,
    scenario_id: str,
    simulated_date: date,
    config: Mapping[str, object],
) -> tuple[str, ...]:
    typed_input = run_input.get("typed_input")
    if (
        not isinstance(typed_input, Mapping)
        or typed_input.get("scenario_id") != scenario_id
        or typed_input.get("simulated_date") != simulated_date.isoformat()
    ):
        raise RuntimeCommandError("replay timeline input identity does not match its day")
    input_config = run_input.get("config")
    selected_config = {key: value for key, value in config.items() if key != "config_hash"}
    if not isinstance(input_config, Mapping) or dict(input_config) != selected_config:
        raise RuntimeCommandError("replay timeline does not name the selected config")
    selected_hash = config.get("config_hash")
    if (
        not isinstance(selected_hash, str)
        or len(selected_hash) != 64
        or any(character not in "0123456789abcdef" for character in selected_hash)
        or run_input.get("config_hash") != f"sha256:{selected_hash}"
    ):
        raise RuntimeCommandError("replay timeline config identity differs")

    raw_requests = run_input.get("requests")
    if (
        not isinstance(raw_requests, list)
        or not 1 <= len(raw_requests) <= _MAX_REPLAY_EXECUTION_ITEMS
    ):
        raise RuntimeCommandError("replay timeline requests must be a bounded list")
    request_ids: list[str] = []
    for request in raw_requests:
        if not isinstance(request, Mapping):
            raise RuntimeCommandError("replay timeline contains an invalid request")
        request_id = request.get("request_id")
        if not isinstance(request_id, str) or not request_id.strip():
            raise RuntimeCommandError("replay timeline contains an invalid request identifier")
        request_ids.append(request_id)
    if len(request_ids) != len(set(request_ids)):
        raise RuntimeCommandError("replay timeline request identifiers must be unique")
    return tuple(request_ids)


def _validate_timeline_config_identity(config: Mapping[str, object]) -> None:
    declared_hash = config.get("config_hash")
    if (
        not isinstance(declared_hash, str)
        or len(declared_hash) != 64
        or any(character not in "0123456789abcdef" for character in declared_hash)
    ):
        raise RuntimeCommandError("replay config hash must be a lowercase SHA-256 identity")
    projection = {key: value for key, value in config.items() if key != "config_hash"}
    computed_hash = hashlib.sha256(_canonical_replay_bytes(projection)).hexdigest()
    if declared_hash != computed_hash:
        raise RuntimeCommandError("replay config hash does not match its RFC 8785 identity")


def _fresh_timeline_run_ids(
    dates: Sequence[date],
    *,
    capture_run_ids: Mapping[date, UUID],
) -> dict[date, UUID]:
    forbidden = set(capture_run_ids.values())
    generated: dict[date, UUID] = {}
    for simulated_date in dates:
        run_id = uuid4()
        while run_id in forbidden:
            run_id = uuid4()
        forbidden.add(run_id)
        generated[simulated_date] = run_id
    return generated


def _timeline_result_projection(
    result: ReplayTimelineResult,
    *,
    timeline: _TimelineInvocation,
) -> dict[str, object]:
    if not isinstance(result, ReplayTimelineResult):
        raise RuntimeCommandError("file timeline returned an invalid result")
    if result.status not in {"completed", "incomplete"}:
        raise RuntimeCommandError("file timeline returned an invalid status")
    if result.corpus_digest != timeline.corpus_digest:
        raise RuntimeCommandError("file timeline returned a different corpus identity")

    result_count = len(result.day_results)
    if result.status == "completed":
        if result_count != len(timeline.dates) or result.next_uncommitted_date is not None:
            raise RuntimeCommandError("completed file timeline has invalid resume state")
    elif (
        not 1 <= result_count <= len(timeline.dates)
        or result.next_uncommitted_date != timeline.dates[result_count - 1]
    ):
        raise RuntimeCommandError("incomplete file timeline has invalid resume state")

    projected_days: list[dict[str, object]] = []
    day_statuses: list[str] = []
    observed_run_ids: set[UUID] = set()
    capture_ids = set(timeline.capture_run_ids.values())
    for index, day_result in enumerate(result.day_results):
        simulated_date = timeline.dates[index]
        projected = _timeline_day_projection(
            day_result,
            simulated_date=simulated_date,
            capture_run_id=timeline.capture_run_ids[simulated_date],
        )
        run_id = day_result.envelope.run_id
        if run_id in capture_ids or run_id in observed_run_ids:
            raise RuntimeCommandError("file timeline returned a duplicate attempt identity")
        observed_run_ids.add(run_id)
        projected_days.append(projected)
        day_statuses.append(day_result.envelope.status)

    if result.status == "completed":
        valid_status_sequence = all(status == "completed" for status in day_statuses)
    else:
        valid_status_sequence = day_statuses[-1] == "incomplete" and all(
            status == "completed" for status in day_statuses[:-1]
        )
    if not valid_status_sequence:
        raise RuntimeCommandError("file timeline returned a contradictory day status sequence")

    return {
        "status": result.status,
        "corpus_digest": result.corpus_digest,
        "day_results": projected_days,
        "next_uncommitted_date": (
            result.next_uncommitted_date.isoformat()
            if result.next_uncommitted_date is not None
            else None
        ),
    }


def _timeline_day_projection(
    result: ReplayResult,
    *,
    simulated_date: date,
    capture_run_id: UUID,
) -> dict[str, object]:
    if not isinstance(result, ReplayResult):
        raise RuntimeCommandError("file timeline returned an invalid day result")
    envelope = result.envelope
    artifact = result.semantic_artifact
    if not isinstance(artifact, Mapping) or not all(isinstance(key, str) for key in artifact):
        raise RuntimeCommandError("file timeline returned an invalid semantic artifact")
    canonical_bytes = _canonical_replay_bytes(dict(artifact))
    if (
        envelope.mode != "replay"
        or envelope.replay_of != capture_run_id
        or envelope.status not in {"completed", "incomplete"}
        or envelope.semantic_digest != result.semantic_digest
        or not isinstance(result.semantic_bytes, bytes)
        or _digest_identity(result.semantic_bytes) != result.semantic_digest
        or result.semantic_bytes != canonical_bytes
    ):
        raise RuntimeCommandError("file timeline returned an invalid day envelope")
    typed_input = artifact.get("typed_input")
    if (
        not isinstance(typed_input, Mapping)
        or typed_input.get("simulated_date") != simulated_date.isoformat()
        or artifact.get("status") != envelope.status
    ):
        raise RuntimeCommandError("file timeline returned a day for a different date")
    coverage = _timeline_coverage_projection(
        artifact,
        status=envelope.status,
    )
    return {
        "simulated_date": simulated_date.isoformat(),
        "envelope": {
            "run_id": str(envelope.run_id),
            "mode": envelope.mode,
            "replay_of": str(envelope.replay_of),
            "status": envelope.status,
            "semantic_digest": envelope.semantic_digest,
        },
        "semantic_digest": result.semantic_digest,
        "coverage": coverage,
    }


def _timeline_coverage_projection(
    artifact: Mapping[str, object],
    *,
    status: str,
) -> dict[str, object]:
    raw_coverage = artifact.get("coverage")
    if isinstance(raw_coverage, Mapping):
        if set(raw_coverage) != {"status", "missing_request_hashes"}:
            raise RuntimeCommandError("file timeline returned invalid day coverage")
        coverage_status = raw_coverage.get("status")
        raw_missing = raw_coverage.get("missing_request_hashes")
    elif isinstance(raw_coverage, list):
        coverage_status, raw_missing = _timeline_list_coverage(
            raw_coverage,
            failures=artifact.get("failure_categories"),
            status=status,
        )
    else:
        raise RuntimeCommandError("file timeline returned invalid day coverage")
    expected_coverage_status = "complete" if status == "completed" else "incomplete"
    if coverage_status != expected_coverage_status or not isinstance(raw_missing, list):
        raise RuntimeCommandError("file timeline returned contradictory day coverage")
    missing = [
        _replay_sha256_identity(value, label="missing recording identity") for value in raw_missing
    ]
    if missing != sorted(set(missing)) or (status == "completed" and missing):
        raise RuntimeCommandError("file timeline returned invalid missing recordings")
    if status == "incomplete" and not missing:
        raise RuntimeCommandError("incomplete file timeline requires an exact recording miss")
    return {
        "status": coverage_status,
        "missing_request_hashes": missing,
    }


def _timeline_list_coverage(
    coverage: list[object],
    *,
    failures: object,
    status: str,
) -> tuple[str, list[object]]:
    expected_status = "complete" if status == "completed" else "incomplete"
    coverage_statuses: list[str] = []
    recording_coverage_statuses: list[str] = []
    for value in coverage:
        if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
            raise RuntimeCommandError("file timeline returned invalid list-shaped coverage")
        item = cast(Mapping[str, object], value)
        fields = set(item)
        if fields not in (
            {"scope", "status"},
            {"scope", "status", "available_requests", "total_requests"},
        ):
            raise RuntimeCommandError("file timeline returned invalid list-shaped coverage")
        scope = item.get("scope")
        item_status = item.get("status")
        if (
            not isinstance(scope, str)
            or not scope.strip()
            or item_status not in {"complete", "partial", "incomplete"}
        ):
            raise RuntimeCommandError("file timeline returned invalid list-shaped coverage")
        if item_status == "partial" and (status != "completed" or scope == "recordings"):
            raise RuntimeCommandError("file timeline returned contradictory list-shaped coverage")
        if "available_requests" in item:
            available = item.get("available_requests")
            total = item.get("total_requests")
            if (
                isinstance(available, bool)
                or not isinstance(available, int)
                or isinstance(total, bool)
                or not isinstance(total, int)
                or total < 1
                or not 0 <= available <= total
            ):
                raise RuntimeCommandError("file timeline returned invalid list-shaped coverage")
        coverage_statuses.append(cast(str, item_status))
        if scope == "recordings":
            recording_coverage_statuses.append(cast(str, item_status))

    if status == "completed":
        if any(item_status == "incomplete" for item_status in coverage_statuses):
            raise RuntimeCommandError("file timeline returned contradictory list-shaped coverage")
    elif recording_coverage_statuses != ["incomplete"]:
        raise RuntimeCommandError("incomplete file timeline requires incomplete recording coverage")

    if not isinstance(failures, list):
        raise RuntimeCommandError("file timeline returned invalid failure categories")
    missing = _timeline_recording_misses(failures)
    if status == "completed" and failures:
        raise RuntimeCommandError("completed file timeline returned failure categories")
    return expected_status, missing


def _timeline_recording_misses(failures: list[object]) -> list[object]:
    missing: list[object] = []
    for value in failures:
        if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
            raise RuntimeCommandError("file timeline returned invalid failure categories")
        failure = cast(Mapping[str, object], value)
        code = failure.get("code")
        if not isinstance(code, str) or not code.strip():
            raise RuntimeCommandError("file timeline returned invalid failure categories")
        if code != "recording_miss":
            if set(failure) != {"code"}:
                raise RuntimeCommandError("file timeline returned invalid failure categories")
            continue
        if not {"code", "missing_request_hash"}.issubset(failure) or not set(failure).issubset(
            {"code", "missing_request_hash", "coverage_impact", "actionable_options"}
        ):
            raise RuntimeCommandError("file timeline returned invalid recording miss evidence")
        request_hash = failure.get("missing_request_hash")
        _replay_sha256_identity(request_hash, label="missing recording identity")
        _validate_recording_miss_details(failure, request_hash=cast(str, request_hash))
        missing.append(request_hash)
    return missing


def _validate_recording_miss_details(
    failure: Mapping[str, object],
    *,
    request_hash: str,
) -> None:
    impact = failure.get("coverage_impact")
    if impact is not None:
        if not isinstance(impact, Mapping) or set(impact) != {
            "available_requests",
            "total_requests",
        }:
            raise RuntimeCommandError("file timeline returned invalid recording miss evidence")
        available = impact.get("available_requests")
        total = impact.get("total_requests")
        if (
            isinstance(available, bool)
            or not isinstance(available, int)
            or isinstance(total, bool)
            or not isinstance(total, int)
            or total < 1
            or not 0 <= available < total
        ):
            raise RuntimeCommandError("file timeline returned invalid recording miss evidence")

    options = failure.get("actionable_options")
    if options is not None:
        if not isinstance(options, list) or len(options) != 1:
            raise RuntimeCommandError("file timeline returned invalid recording miss evidence")
        option = options[0]
        if (
            not isinstance(option, Mapping)
            or set(option) != {"action", "request_hash", "requires_authorization"}
            or option.get("action") != "authorized_capture"
            or option.get("request_hash") != request_hash
            or option.get("requires_authorization") is not True
        ):
            raise RuntimeCommandError("file timeline returned invalid recording miss evidence")


def _canonical_replay_date(value: object, *, label: str) -> date:
    if not isinstance(value, str):
        raise RuntimeCommandError(f"{label} must be an ISO date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise RuntimeCommandError(f"{label} must be an ISO date") from error
    if parsed.isoformat() != value:
        raise RuntimeCommandError(f"{label} must be a canonical ISO date")
    return parsed


def _canonical_replay_timestamp(value: object, *, label: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise RuntimeCommandError(f"{label} must be an explicit UTC timestamp")
    try:
        parsed = datetime.fromisoformat(f"{value[:-1]}+00:00")
    except ValueError as error:
        raise RuntimeCommandError(f"{label} must be a valid UTC timestamp") from error
    return parsed.astimezone(timezone.utc)


def _canonical_replay_uuid(value: object, *, label: str) -> UUID:
    if not isinstance(value, str):
        raise RuntimeCommandError(f"{label} must be a UUID")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise RuntimeCommandError(f"{label} must be a UUID") from error
    if str(parsed) != value:
        raise RuntimeCommandError(f"{label} must be a canonical UUID")
    return parsed


def _replay_sha256_identity(value: object, *, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith("sha256:")
        or len(value) != 71
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise RuntimeCommandError(f"{label} must be a SHA-256 identity")
    return value


def _digest_identity(value: bytes) -> str:
    return f"sha256:{hashlib.sha256(value).hexdigest()}"


def _canonical_replay_bytes(value: object) -> bytes:
    try:
        public = import_module("nodetrust_orchestration")
        canonicalize = cast(
            Callable[[object], object],
            getattr(public, "canonicalize_rfc8785"),
        )
        canonical = canonicalize(value)
    except (AttributeError, ImportError, OverflowError, TypeError, ValueError) as error:
        raise RuntimeCommandError("replay value cannot be represented as canonical JSON") from error
    if not isinstance(canonical, bytes):
        raise RuntimeCommandError("replay canonicalizer returned an invalid value")
    return canonical


def _replay_result_projection(result: ReplayResult) -> dict[str, object]:
    envelope = result.envelope
    if envelope.replay_of is None:
        raise RuntimeCommandError("file replay returned an envelope without replay lineage")
    return {
        "envelope": {
            "run_id": str(envelope.run_id),
            "mode": envelope.mode,
            "replay_of": str(envelope.replay_of),
            "status": envelope.status,
            "semantic_digest": envelope.semantic_digest,
        },
        "request_hashes": list(result.request_hashes),
        "semantic_artifact": dict(result.semantic_artifact),
        "semantic_digest": result.semantic_digest,
    }


def _bounded_regular_file(path: Path, *, max_bytes: int) -> bytes:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
            raise RuntimeCommandError("configured path must be a bounded regular file")
        content = path.read_bytes()
    except OSError as error:
        raise RuntimeCommandError("configured file cannot be read") from error
    if len(content) > max_bytes:
        raise RuntimeCommandError("configured file exceeds the byte limit")
    return content


def _loopback_base_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or parsed.port is None
    ):
        raise RuntimeCommandError("API base URL must be an explicit loopback HTTP endpoint")
    return value.rstrip("/")


def _projector_database_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError as error:
        raise RuntimeCommandError(
            "NODETRUST_PROJECTOR_DATABASE_URL must be an explicit PostgreSQL DSN"
        ) from error
    if (
        parsed.scheme not in {"postgres", "postgresql"}
        or parsed.hostname is None
        or not parsed.path.strip("/")
        or parsed.fragment
    ):
        raise RuntimeCommandError(
            "NODETRUST_PROJECTOR_DATABASE_URL must be an explicit PostgreSQL DSN"
        )
    return value


def _graph_endpoint(value: str) -> str:
    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError as error:
        raise RuntimeCommandError(
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST must name one explicit Neo4j endpoint"
        ) from error
    if (
        parsed.scheme not in _GRAPH_URI_SCHEMES
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeCommandError(
            "NODETRUST_GRAPH_ENDPOINT_ALLOWLIST must name one explicit Neo4j endpoint"
        )
    return value


def _verify_graph_rebuild(
    *,
    applied: object,
    events: Sequence[_ProjectionEvent],
    digest: object,
) -> None:
    if type(applied) is not int or applied < 0 or applied != len(events):
        raise RuntimeError("graph rebuild returned an invalid event count")
    if (
        not isinstance(digest, str)
        or not digest.startswith("sha256:")
        or len(digest) != 71
        or any(character not in "0123456789abcdef" for character in digest[7:])
    ):
        raise RuntimeError("graph rebuild returned an invalid semantic digest")


def _graph_rebuild_failure() -> RuntimeCommandError:
    return RuntimeCommandError(
        "graph rebuild failed; check the configured projector and graph capabilities, "
        "then retry from event zero"
    )


def _close_graph_after_failure(runtime: _GraphProjectionRuntime) -> None:
    try:
        runtime.close()
    except Exception:
        pass


def _required_environment(name: str) -> str:
    value = os.environ.get(name)
    if value is None or not value.strip():
        raise RuntimeCommandError(f"{name} is required")
    return value


def _is_current_migration_report(
    report: object,
) -> TypeGuard[nodetrust_storage.MigrationReport]:
    return (
        isinstance(report, nodetrust_storage.MigrationReport)
        and report.current is True
        and _is_migration_version_sequence(report.applied_versions)
        and _is_migration_version_sequence(report.existing_versions)
    )


def _is_migration_version_sequence(value: object) -> bool:
    return isinstance(value, tuple) and all(
        isinstance(version, str) and bool(version.strip()) for version in value
    )


def _positive_float_environment(name: str, default: float) -> float:
    raw = os.environ.get(name)
    try:
        value = default if raw is None else float(raw)
    except ValueError as error:
        raise RuntimeCommandError(f"{name} must be a positive number") from error
    if value <= 0 or value > 3600:
        raise RuntimeCommandError(f"{name} must be a bounded positive number")
    return value


def _positive_int_environment(name: str, default: int) -> int:
    raw = os.environ.get(name)
    try:
        value = default if raw is None else int(raw)
    except ValueError as error:
        raise RuntimeCommandError(f"{name} must be a positive integer") from error
    if value <= 0 or value > 67_108_864:
        raise RuntimeCommandError(f"{name} must be a bounded positive integer")
    return value


def _string_list(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise RuntimeCommandError(f"{label} must contain only nonblank names")
    return tuple(cast(list[str], value))


__all__ = [
    "RuntimeCommandError",
    "RuntimeScorer",
    "RuntimeServices",
    "create_recovery_runtime",
    "load_config",
]
