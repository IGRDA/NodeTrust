"""Verify that the container's fixed installed worker process is alive."""

from __future__ import annotations

import os
from pathlib import Path

ROLE_COMMANDS = {
    "planner": "nodetrust-planner",
    "research-worker": "nodetrust-research-worker",
    "claimset-signer": "nodetrust-claimset-signer",
    "committer": "nodetrust-committer",
    "projector": "nodetrust-projector",
}


def _running_commands() -> set[str]:
    commands: set[str] = set()
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            arguments = (process / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        commands.update(Path(argument.decode(errors="ignore")).name for argument in arguments)
    return commands


def main() -> None:
    expected = ROLE_COMMANDS.get(os.environ.get("NODETRUST_ROLE", ""))
    if expected is None or expected not in _running_commands():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
