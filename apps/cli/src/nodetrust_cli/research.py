"""`nodetrust research <name>` — drive the loop from the operator surface (spec 005)."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast
from urllib.parse import quote

from nodetrust_cli.research_loop import research_name

from .dev import _read_dev_environment, ensure_dev_secrets

_ROOT = Path(__file__).resolve().parents[4]
_RUN_CONFIG = _ROOT / "experiments" / "configs" / "m1-synthetic.json"
_CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"


def _database_url() -> str:
    configured = os.environ.get("NODETRUST_CORPUS_DATABASE_URL")
    if configured:
        return configured
    values = _read_dev_environment(ensure_dev_secrets())
    return (
        "postgresql://nodetrust_bootstrap:"
        f"{quote(values['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:55432/nodetrust"
    )


def research(names: Sequence[str]) -> Mapping[str, object]:
    """Research each name as its own bounded run; one failure does not abort the rest."""

    outcomes: list[Mapping[str, object]] = []
    for name in names:
        outcome = research_name(
            name,
            database_url=_database_url(),
            repository_root=_ROOT,
            run_config_path=_RUN_CONFIG,
            config_hash=_CONFIG_HASH,
        )
        outcomes.append(outcome.as_dict())
    committed = sum(1 for item in outcomes if item.get("outcome") == "committed")
    facts = sum(len(cast(Sequence[object], item.get("fact_ids") or ())) for item in outcomes)
    return {
        "requested": len(names),
        "committed": committed,
        "facts": facts,
        "outcomes": outcomes,
    }


__all__ = ["research"]
