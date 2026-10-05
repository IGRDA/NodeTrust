"""Public NodeTrust operator CLI with lazy command imports for capability-minimal workers."""

from collections.abc import Mapping, Sequence
from typing import TextIO


def main(
    argv: Sequence[str] | None = None,
    *,
    services: object | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    from .main import main as command

    return command(argv, services=services, stdout=stdout, stderr=stderr)


def diff_experiments(
    *, left_run: Mapping[str, object], right_run: Mapping[str, object]
) -> dict[str, object]:
    from .experiment import diff_experiments as operation

    return operation(left_run=left_run, right_run=right_run)


__all__ = ("diff_experiments", "main")
