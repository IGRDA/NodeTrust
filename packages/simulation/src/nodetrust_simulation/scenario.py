"""Validation helpers for bounded deterministic simulation inputs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import cast


class ScenarioError(ValueError):
    """A simulation input is not closed enough for deterministic replay."""


def validate_one_day_input(run_input: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    """Return the closed request sequence after checking one synthetic UTC day."""

    required = {
        "schema_version",
        "contract_versions",
        "config",
        "config_hash",
        "world_clock",
        "source_snapshot_digest",
        "seed",
        "typed_input",
        "requests",
    }
    if set(run_input) != required:
        raise ScenarioError("one-day run input has missing or additional fields")
    world_clock = run_input["world_clock"]
    if not isinstance(world_clock, Mapping) or world_clock.get("mode") != "synthetic":
        raise ScenarioError("one-day replay requires a synthetic WorldClock")
    start = _parse_utc(world_clock.get("day_start"), "world_clock.day_start")
    end = _parse_utc(world_clock.get("day_end"), "world_clock.day_end")
    if (end - start).total_seconds() != 86_400:
        raise ScenarioError("the M1 scenario must cover exactly one UTC day")
    if start.hour or start.minute or start.second or start.microsecond:
        raise ScenarioError("the M1 scenario day must start at UTC midnight")
    requests = run_input["requests"]
    if not isinstance(requests, Sequence) or isinstance(requests, (str, bytes, bytearray)):
        raise ScenarioError("requests must be a bounded sequence")
    if not 1 <= len(requests) <= 10_000:
        raise ScenarioError("requests must contain between 1 and 10000 entries")
    parsed: list[Mapping[str, object]] = []
    seen: set[str] = set()
    for request in requests:
        if not isinstance(request, Mapping):
            raise ScenarioError("every request must be an object")
        request_id = request.get("request_id")
        if not isinstance(request_id, str) or not request_id.strip() or request_id in seen:
            raise ScenarioError("request_id values must be non-blank and unique")
        seen.add(request_id)
        parsed.append(cast(Mapping[str, object], request))
    return tuple(parsed)


def _parse_utc(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ScenarioError(f"{field} must be an explicit UTC timestamp")
    try:
        parsed = datetime.fromisoformat(f"{value[:-1]}+00:00")
    except ValueError as error:
        raise ScenarioError(f"{field} is not a valid timestamp") from error
    return parsed


__all__ = ["ScenarioError", "validate_one_day_input"]
