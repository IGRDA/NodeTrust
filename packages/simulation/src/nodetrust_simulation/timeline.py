"""Deterministic chronological composition over one-day replay."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal, Protocol, cast
from uuid import UUID

from .corpus import DatedReplayCorpus, FrozenJsonValue, JsonValue, thaw_json
from .replay import ReplayResult
from .scenario import ScenarioError

_MAX_DAYS = 10_000


class DayReplayRunner(Protocol):
    """The accepted one-day replay boundary used by a timeline."""

    def run_one_day(
        self,
        run_input: Mapping[str, object],
        *,
        run_id: UUID,
        replay_of: UUID,
        execution_order: Sequence[str],
    ) -> ReplayResult: ...


class TimelineCheckpointStore(Protocol):
    """Completed-day checkpoint boundary; incomplete attempts are never stored."""

    def get_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
    ) -> ReplayResult | None: ...

    def commit_completed(
        self,
        corpus_digest: str,
        simulated_date: date,
        result: ReplayResult,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class ReplayTimelineResult:
    """The chronological prefix completed or attempted by one invocation."""

    status: Literal["completed", "incomplete"]
    corpus_digest: str
    day_results: tuple[ReplayResult, ...]
    next_uncommitted_date: date | None


class ReplayTimelineRunner:
    """Resume a corpus without rerunning a previously committed day."""

    __slots__ = ("_checkpoints", "_day_runner")

    def __init__(
        self,
        *,
        day_runner: DayReplayRunner,
        checkpoints: TimelineCheckpointStore,
    ) -> None:
        self._day_runner = day_runner
        self._checkpoints = checkpoints

    def run(
        self,
        corpus: DatedReplayCorpus,
        *,
        run_ids: Mapping[date, UUID],
        execution_orders: Mapping[date, Sequence[str]],
    ) -> ReplayTimelineResult:
        """Replay the uncommitted chronological suffix and stop at the first miss."""

        dates = frozenset(day.simulated_date for day in corpus.days)
        if frozenset(run_ids) != dates:
            raise ScenarioError("run_ids must name every corpus date exactly once")
        if frozenset(execution_orders) != dates:
            raise ScenarioError("execution_orders must name every corpus date exactly once")
        if any(not isinstance(run_id, UUID) for run_id in run_ids.values()):
            raise TypeError("run_ids values must be UUIDs")

        results: list[ReplayResult] = []
        for day in corpus.days:
            completed = self._checkpoints.get_completed(
                corpus.corpus_digest,
                day.simulated_date,
            )
            if completed is not None:
                _validate_checkpoint(completed, replay_of=day.capture_run_id)
                results.append(completed)
                continue

            result = self._day_runner.run_one_day(
                _one_day_input(day.run_input, simulated_date=day.simulated_date),
                run_id=run_ids[day.simulated_date],
                replay_of=day.capture_run_id,
                execution_order=execution_orders[day.simulated_date],
            )
            results.append(result)
            if result.envelope.status == "incomplete":
                return ReplayTimelineResult(
                    status="incomplete",
                    corpus_digest=corpus.corpus_digest,
                    day_results=tuple(results),
                    next_uncommitted_date=day.simulated_date,
                )
            if result.envelope.status != "completed":
                raise ScenarioError("one-day replay returned an unsupported status")
            self._checkpoints.commit_completed(
                corpus.corpus_digest,
                day.simulated_date,
                result,
            )

        return ReplayTimelineResult(
            status="completed",
            corpus_digest=corpus.corpus_digest,
            day_results=tuple(results),
            next_uncommitted_date=None,
        )


def iter_daily_clocks(
    first_clock: Mapping[str, object],
    *,
    days: int,
) -> tuple[Mapping[str, object], ...]:
    """Derive mapped daily clocks solely from one injected CTR-028 clock."""

    if isinstance(days, bool) or not isinstance(days, int):
        raise TypeError("days must be an integer")
    if not 0 <= days <= _MAX_DAYS:
        raise ValueError(f"days must be between 0 and {_MAX_DAYS}")
    clock = _clock_json(first_clock)
    as_of = _parse_as_of(clock.get("as_of"))
    return tuple(
        {
            **_plain_mapping(clock),
            "as_of": _utc_text(as_of + timedelta(days=offset)),
        }
        for offset in range(days)
    )


def _clock_json(value: Mapping[str, object]) -> Mapping[str, JsonValue]:
    if not isinstance(value, Mapping):
        raise TypeError("first_clock must be a mapping")
    converted = thaw_json(cast(FrozenJsonValue, value))
    if not isinstance(converted, dict):
        raise TypeError("first_clock must be a mapping")
    if frozenset(converted) != frozenset(
        {"schema_version", "mode", "as_of", "seed", "provenance"}
    ):
        raise ScenarioError("first_clock has missing or additional fields")
    if converted["schema_version"] != "1.0.0":
        raise ScenarioError("first_clock.schema_version must be '1.0.0'")
    if converted["mode"] != "synthetic":
        raise ScenarioError("timeline replay requires a synthetic WorldClock")
    seed = converted["seed"]
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError("first_clock.seed must be an integer")
    provenance = converted["provenance"]
    if not isinstance(provenance, dict):
        raise TypeError("first_clock.provenance must be an object")
    return converted


def _parse_as_of(value: JsonValue | None) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ScenarioError("first_clock.as_of must be an explicit UTC timestamp")
    try:
        parsed = datetime.fromisoformat(f"{value[:-1]}+00:00")
    except ValueError as error:
        raise ScenarioError("first_clock.as_of must be a valid timestamp") from error
    return parsed.astimezone(UTC)


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _plain_mapping(value: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    plain = thaw_json(cast(FrozenJsonValue, value))
    if not isinstance(plain, dict):
        raise TypeError("value must be an object")
    return plain


def _one_day_input(
    captured: Mapping[str, FrozenJsonValue],
    *,
    simulated_date: date,
) -> Mapping[str, object]:
    plain = thaw_json(cast(FrozenJsonValue, captured))
    if not isinstance(plain, dict):
        raise ScenarioError("captured daily run input must be an object")
    plain.pop("source_snapshot", None)
    raw_clock = plain.get("world_clock")
    if not isinstance(raw_clock, dict):
        raise ScenarioError("captured world_clock must be an object")
    day_start = datetime.combine(simulated_date, time.min, UTC)
    raw_clock["day_start"] = _utc_text(day_start)
    raw_clock["day_end"] = _utc_text(day_start + timedelta(days=1))
    return cast(Mapping[str, object], plain)


def _validate_checkpoint(result: ReplayResult, *, replay_of: UUID) -> None:
    if result.envelope.status != "completed":
        raise ScenarioError("checkpoint store returned an incomplete result")
    if result.envelope.mode != "replay" or result.envelope.replay_of != replay_of:
        raise ScenarioError("checkpoint does not belong to the captured day")
    if result.envelope.semantic_digest != result.semantic_digest:
        raise ScenarioError("checkpoint envelope and semantic digest disagree")


__all__ = [
    "DayReplayRunner",
    "ReplayTimelineResult",
    "ReplayTimelineRunner",
    "TimelineCheckpointStore",
    "iter_daily_clocks",
]
