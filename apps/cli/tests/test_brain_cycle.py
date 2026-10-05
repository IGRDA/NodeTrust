"""T060: closed `nodetrust brain cycle` grammar and unchanged-state evidence."""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Protocol, cast

import pytest
from nodetrust_cli import main as public_main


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


class _BrainCycleServices:
    def __init__(
        self, *, result: Mapping[str, object] | None = None, error: ValueError | None = None
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[int] = []

    def brain_cycle(self, *, max_runs_per_cycle: int) -> Mapping[str, object]:
        self.calls.append(max_runs_per_cycle)
        if self.error is not None:
            raise self.error
        if self.result is None:
            raise AssertionError("test service has no configured result")
        return self.result


def _result() -> dict[str, object]:
    return {"proposals": [], "runs_examined": 0, "state": "unchanged"}


def _invoke(argv: Sequence[str], services: _BrainCycleServices) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    exit_code = main(argv, services=services, stdout=stdout, stderr=stderr)
    return exit_code, stdout.getvalue(), stderr.getvalue()


def test_brain_cycle_forwards_exactly_the_requested_ceiling() -> None:
    services = _BrainCycleServices(result=_result())

    exit_code, stdout, stderr = _invoke(["brain", "cycle", "--max-runs", "3"], services)

    assert exit_code == 0
    assert stderr == ""
    assert stdout.strip() != ""
    assert services.calls == [3]


def test_an_empty_cycle_is_reported_as_unchanged_state_not_an_error() -> None:
    services = _BrainCycleServices(result=_result())

    exit_code, _, stderr = _invoke(["brain", "cycle", "--max-runs", "1"], services)

    assert exit_code == 0
    assert stderr == ""


@pytest.mark.parametrize(
    "argv",
    [
        ["brain", "cycle"],
        ["brain", "cycle", "unexpected"],
        ["brain", "cycle", "--max-runs", "3", "--max-runs", "3"],
        ["brain", "cycle", "--unknown-option", "3"],
        ["brain", "cycle", "--max-runs", ""],
        ["brain", "cycle", "--max-runs", "0"],
        ["brain", "cycle", "--max-runs", "-1"],
        ["brain", "cycle", "--max-runs", "not-a-number"],
        ["brain", "cycle", "--max-runs", "3.5"],
    ],
)
def test_invalid_brain_cycle_grammar_fails_before_service_resolution(argv: list[str]) -> None:
    services = _BrainCycleServices(result=_result())

    exit_code, stdout, stderr = _invoke(argv, services)

    assert exit_code == 2
    assert stdout == ""
    assert stderr.strip()
    assert services.calls == []


def test_unhandled_service_failure_preserves_the_existing_cli_error_boundary() -> None:
    services = _BrainCycleServices(error=ValueError("sealed evaluator unreachable"))

    exit_code, stdout, stderr = _invoke(["brain", "cycle", "--max-runs", "5"], services)

    assert exit_code == 1
    assert stdout == ""
    assert stderr == "sealed evaluator unreachable\n"
    assert services.calls == [5]
