"""Credential-free deterministic GLEIF corpus seeding."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import cast
from urllib.parse import quote
from urllib.request import Request, urlopen

import psycopg
from nodetrust_sources.gleif_seed import Fetch, gleif_seed_record, record_url
from psycopg.types.json import Jsonb

from .dev import DevCommandError, _read_dev_environment, ensure_dev_secrets

_ROOT = Path(__file__).resolve().parents[4]
_CACHE = Path(os.environ.get("NODETRUST_GLEIF_CACHE_DIR", _ROOT / ".dev-secrets" / "gleif-cache"))
_MAX_RESPONSE_BYTES = 1_048_576


def seed_gleif(*, leis_path: str, from_cache: bool) -> Mapping[str, object]:
    """Fetch/cache each public LEI response and commit its deterministic projection."""

    leis = tuple(_leis(Path(leis_path)))
    outcomes: list[dict[str, str]] = []
    records: list[dict[str, object]] = []
    fetch = _cache_fetch(from_cache=from_cache)
    for lei in leis:
        try:
            records.append(gleif_seed_record(lei, fetch))
            outcomes.append({"lei": lei, "outcome": "prepared"})
        except (OSError, ValueError) as error:
            outcomes.append({"lei": lei, "outcome": "failed", "reason": type(error).__name__})
    if records:
        commit_result = _commit(records)
        outcomes = [
            {**outcome, "outcome": "committed"} if outcome["outcome"] == "prepared" else outcome
            for outcome in outcomes
        ]
    new_entities = commit_result.get("new_entities", 0) if records else 0
    new_facts = commit_result.get("new_facts", 0) if records else 0
    if isinstance(new_entities, bool) or not isinstance(new_entities, int):
        raise DevCommandError("GLEIF seed commit returned an invalid entity count")
    if isinstance(new_facts, bool) or not isinstance(new_facts, int):
        raise DevCommandError("GLEIF seed commit returned an invalid fact count")
    return {
        "requested": len(leis),
        "prepared": len(records),
        "new_entities": new_entities,
        "new_facts": new_facts,
        "outcomes": outcomes,
    }


def _leis(path: Path) -> Iterable[str]:
    for line in path.read_text(encoding="utf-8").splitlines():
        lei = line.strip().upper()
        if not lei or lei.startswith("#"):
            continue
        if len(lei) != 20 or not lei.isalnum():
            raise ValueError("LEI fixture contains an invalid identifier")
        yield lei


def _cached_document(cache_name: str, url: str, *, from_cache: bool) -> bytes:
    _CACHE.mkdir(parents=True, exist_ok=True)
    target = _CACHE / cache_name
    if target.is_file():
        return target.read_bytes()
    if from_cache:
        raise OSError("GLEIF cache entry is unavailable")
    request = Request(
        url,
        headers={"Accept": "application/vnd.api+json", "User-Agent": "NodeTrust-MVP/1.0"},
    )
    with urlopen(request, timeout=20) as response:  # noqa: S310 -- public fixed origin only
        payload = cast(bytes, response.read(_MAX_RESPONSE_BYTES + 1))
    if len(payload) > _MAX_RESPONSE_BYTES:
        raise ValueError("GLEIF response exceeds the 1 MiB source bound")
    target.write_bytes(payload)
    target.chmod(0o600)
    return payload


def _cache_fetch(*, from_cache: bool) -> Fetch:
    return lambda cache_name, url: _cached_document(cache_name, url, from_cache=from_cache)


def _document(lei: str, *, from_cache: bool) -> bytes:
    return _cached_document(f"{lei}.json", record_url(lei), from_cache=from_cache)


def _record(lei: str, document: bytes, *, from_cache: bool) -> dict[str, object]:
    """Build a record from an already-fetched LEI document; parents come from the cache."""
    cached = _cache_fetch(from_cache=from_cache)
    return gleif_seed_record(
        lei, lambda name, url: document if name == f"{lei}.json" else cached(name, url)
    )


def _commit(records: list[dict[str, object]]) -> Mapping[str, object]:
    configured_url = os.environ.get("NODETRUST_GLEIF_COMMIT_DATABASE_URL")
    if configured_url:
        database_url = configured_url
    else:
        values = _read_dev_environment(ensure_dev_secrets())
        database_url = (
            "postgresql://nodetrust_bootstrap:"
            f"{quote(values['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:55432/nodetrust"
        )
    try:
        with psycopg.connect(database_url) as connection:
            connection.execute("SET ROLE nodetrust_committer")
            row = connection.execute("SELECT public.commit_gleif_seed(%s::jsonb)", (Jsonb(records),)).fetchone()
            connection.commit()
            if row is None or not isinstance(row[0], Mapping):
                raise DevCommandError("GLEIF seed commit returned an invalid result")
            return cast(Mapping[str, object], row[0])
    except psycopg.Error as error:
        raise DevCommandError("GLEIF seed commit failed") from error


__all__ = ["seed_gleif"]
