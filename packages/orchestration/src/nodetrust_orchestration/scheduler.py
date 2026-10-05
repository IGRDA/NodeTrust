"""Bounded entity scheduler with deterministic and concurrent modes."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from typing import cast


class EntityScheduler:
    """Deduplicate jobs and enforce global plus per-entity concurrency bounds."""

    def __init__(self, *, mode: str, seed: int, max_concurrency: int) -> None:
        if mode not in {"concurrent", "deterministic"}:
            raise ValueError("mode must be concurrent or deterministic")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise TypeError("seed must be an integer")
        if isinstance(max_concurrency, bool) or max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive")
        if mode == "deterministic" and max_concurrency != 1:
            raise ValueError("deterministic mode requires max_concurrency=1")
        self._mode = mode
        self._seed = seed
        self._max_concurrency = max_concurrency

    async def run(
        self,
        jobs: Sequence[Mapping[str, object]],
        worker: Callable[[Mapping[str, object]], Awaitable[object]],
    ) -> tuple[object, ...]:
        """Run unique jobs with stable scheduling and detached worker inputs."""
        if not callable(worker):
            raise TypeError("worker must be callable")
        ordered = self._ordered_unique_jobs(jobs)
        if self._mode == "deterministic":
            results: list[object] = []
            for job in ordered:
                results.append(await worker(deepcopy(job)))
            return tuple(results)

        semaphore = asyncio.Semaphore(self._max_concurrency)
        entity_locks = {
            cast(str, job["entity_id"]): asyncio.Lock()
            for job in ordered
        }

        async def execute(job: dict[str, object]) -> object:
            entity_id = cast(str, job["entity_id"])
            async with entity_locks[entity_id]:
                async with semaphore:
                    return await worker(deepcopy(job))

        return tuple(await asyncio.gather(*(execute(job) for job in ordered)))

    def _ordered_unique_jobs(
        self,
        jobs: Sequence[Mapping[str, object]],
    ) -> tuple[dict[str, object], ...]:
        if isinstance(jobs, (str, bytes, bytearray)):
            raise TypeError("jobs must be a sequence of mappings")
        by_id: dict[str, dict[str, object]] = {}
        canonical_by_id: dict[str, bytes] = {}
        for index, job in enumerate(jobs):
            if not isinstance(job, Mapping):
                raise TypeError(f"jobs[{index}] must be a mapping")
            detached = deepcopy(dict(job))
            job_id = _nonblank(detached.get("job_id"), label=f"jobs[{index}].job_id")
            _nonblank(detached.get("entity_id"), label=f"jobs[{index}].entity_id")
            _nonblank(detached.get("ordering_key"), label=f"jobs[{index}].ordering_key")
            try:
                canonical = json.dumps(
                    detached,
                    allow_nan=False,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            except (TypeError, ValueError) as error:
                raise ValueError(f"jobs[{index}] is not deterministic JSON") from error
            previous = canonical_by_id.get(job_id)
            if previous is not None and previous != canonical:
                raise ValueError("duplicate job_id has conflicting content")
            canonical_by_id[job_id] = canonical
            by_id[job_id] = detached

        def stable_key(job: dict[str, object]) -> tuple[str, str, str]:
            job_id = cast(str, job["job_id"])
            ordering_key = cast(str, job["ordering_key"])
            seeded = hashlib.sha256(
                f"{self._seed}\0{ordering_key}\0{job_id}".encode("utf-8")
            ).hexdigest()
            return seeded, ordering_key, job_id

        return tuple(sorted(by_id.values(), key=stable_key))


def _nonblank(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonblank string")
    return value
