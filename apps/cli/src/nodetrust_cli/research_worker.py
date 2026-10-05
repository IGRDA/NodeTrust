"""Drain the research mailbox through the real loop (spec 005, FR-211).

**What this does and does not separate.** `M1ApplicationPipeline` composes all nine ports in
one process and enforces that Producer and Committer are distinct *objects*; INV-109 is checked
at that level. It is not process isolation: the stronger separation the architecture describes —
the Researcher running in a process that holds no database handle at all — is what
`apps/worker/production_ports.py` builds with mailboxes, and is not what this drain does.

What the mailbox still buys here is real: the API never runs research and never writes facts. It
publishes a request and returns; this worker, holding the committer credential the API does not
have, picks it up.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Final

from nodetrust_orchestration import ArtifactMailbox

from nodetrust_cli.research_loop import research_name

_ACTOR: Final = "mvp-register-researcher"
_MAX_BYTES: Final = 1_048_576
_ROOT: Final = Path(
    os.environ.get("NODETRUST_MVP_MAILBOX_ROOT", "/var/lib/nodetrust/mailboxes/research-task")
)
_REPOSITORY: Final = Path(os.environ.get("NODETRUST_REPOSITORY_ROOT", "/opt/nodetrust"))
_RUN_CONFIG: Final = Path(
    os.environ.get("NODETRUST_RUN_CONFIG_PATH", "/opt/nodetrust/config/run-config.json")
)
_CONFIG_HASH: Final = os.environ.get(
    "NODETRUST_RUN_CONFIG_HASH",
    "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54",
)
_RESULTS: Final = Path(os.environ.get("NODETRUST_RESEARCH_RESULT_ROOT", "/var/lib/nodetrust/research-results"))


def drain_once() -> int:
    """Claim one queued name, research it, and record the outcome. Returns 1 if it worked."""

    mailbox = ArtifactMailbox(_ROOT, max_artifact_bytes=_MAX_BYTES)
    lease = mailbox.claim_next(target_actor=_ACTOR, owner_id=_ACTOR)
    if lease is None:
        return 0
    try:
        payload = json.loads(mailbox.read_payload(lease, owner_id=_ACTOR))
        name = payload.get("name") if isinstance(payload, dict) else None
        assigned = payload.get("run_id") if isinstance(payload, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ValueError("research request carries no name")
        database_url = os.environ.get("NODETRUST_RESEARCH_DATABASE_URL")
        if not database_url:
            raise RuntimeError("NODETRUST_RESEARCH_DATABASE_URL is required for the committer")
        outcome = research_name(
            name,
            database_url=database_url,
            repository_root=_REPOSITORY,
            run_config_path=_RUN_CONFIG,
            config_hash=_CONFIG_HASH,
            run_id=assigned if isinstance(assigned, str) and assigned else None,
        )
        # Best effort: the facts are already committed by this point. Failing the lease over an
        # unwritable status file would re-run research that has already succeeded.
        try:
            _RESULTS.mkdir(parents=True, exist_ok=True)
            (_RESULTS / f"{outcome.run_id}.json").write_text(
                json.dumps(outcome.as_dict(), default=str, sort_keys=True), encoding="utf-8"
            )
        except OSError as error:
            print(f"research result not retained ({error}); the commit itself succeeded")
        mailbox.complete(lease, owner_id=_ACTOR)
        return 1
    except Exception:
        mailbox.release(lease, owner_id=_ACTOR)
        raise


def main() -> None:
    while drain_once():
        pass


if __name__ == "__main__":
    main()
