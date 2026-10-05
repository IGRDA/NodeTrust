"""Drive one bounded research run from a company name (FR-202, FR-210)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

from .adapters import AdjudicationUnavailable, SourceRefused, build_pipeline
from .keys import DEV_KEY_ID, ensure_dev_signing_key

_SEARCH = "https://api.gleif.org/api/v1/lei-records?filter%5Bentity.legalName%5D="
_FULLTEXT = "https://api.gleif.org/api/v1/lei-records?filter%5Bfulltext%5D="
_USER_AGENT = os.environ.get(
    "NODETRUST_SOURCE_USER_AGENT", "NodeTrust Research admin@nodetrust.local"
)


@dataclass
class ResearchOutcome:
    """The truthful result of one bounded run."""

    name: str
    run_id: str
    outcome: str
    lei: str | None = None
    resolved_name: str | None = None
    state: str | None = None
    fact_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    document_version_ids: tuple[str, ...] = ()
    semantic_digest: str | None = None
    failure_codes: tuple[str, ...] = ()
    detail: str | None = None
    telemetry: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return cast(dict[str, object], asdict(self))


def _get(url: str, *, timeout: int = 30) -> Mapping[str, object] | None:
    request = Request(url, headers={"Accept": "application/vnd.api+json", "User-Agent": _USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 -- allowlisted origin
            return cast(Mapping[str, object], json.loads(response.read(1_048_576)))
    except (HTTPError, URLError, ValueError, json.JSONDecodeError):
        return None


def resolve_name(name: str) -> tuple[str, str] | None:
    """Resolve a company name to `(lei, legal_name)` through the register, or nothing.

    An exact legal-name filter is tried first. Fulltext is a fallback and is accepted only when
    the register's own normalised legal name matches the query, so a loose search cannot
    silently research a different company (BEH-045).
    """

    cleaned = name.strip()
    if not cleaned:
        return None

    def first(document: Mapping[str, object] | None) -> tuple[str, str] | None:
        rows = cast(list[Any], (document or {}).get("data") or [])
        if not rows:
            return None
        attributes = cast(Mapping[str, Any], rows[0]["attributes"])
        legal = cast(Mapping[str, Any], attributes["entity"]["legalName"])
        return str(attributes["lei"]), str(legal["name"])

    exact = first(_get(_SEARCH + quote(cleaned)))
    if exact is not None:
        return exact

    candidate = first(_get(_FULLTEXT + quote(cleaned) + "&page%5Bsize%5D=1"))
    if candidate is None:
        return None
    normalised = "".join(ch for ch in candidate[1].upper() if ch.isalnum())
    wanted = "".join(ch for ch in cleaned.upper() if ch.isalnum())
    return candidate if normalised == wanted else None


def research_name(
    name: str,
    *,
    database_url: str,
    repository_root: Path,
    run_config_path: Path,
    config_hash: str,
    artifact_root: Path | None = None,
    blob_root: Path | None = None,
    cache_root: Path | None = None,
    run_id: str | None = None,
) -> ResearchOutcome:
    """Research one company name end to end and return what actually happened."""

    started = time.monotonic()
    started_at = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    # When the API queued this name it already told the caller which run to poll, so adopt
    # that identity rather than minting a second one nobody was given.
    run_id = run_id or str(uuid4())
    secrets = repository_root / ".dev-secrets"
    artifacts = artifact_root or (secrets / "claimset-artifacts")
    blobs = blob_root or (secrets / "research-blobs")
    key_path = ensure_dev_signing_key(secrets / "claimset-signing-key.pem")

    resolved = resolve_name(name)
    if resolved is None:
        return ResearchOutcome(
            name=name,
            run_id=run_id,
            outcome="not_found",
            detail="No register entry matches this name. Nothing was committed.",
            telemetry={"source_requests": 2, "wall_seconds": round(time.monotonic() - started, 3)},
        )
    lei, legal_name = resolved

    pipeline, documents, committer = build_pipeline(
        database_url=database_url,
        artifact_root=artifacts,
        blob_root=blobs,
        private_key_path=key_path,
        run_config_path=run_config_path,
        config_hash=config_hash,
        key_id=DEV_KEY_ID,
        cache_root=cache_root,
        started_at=started_at,
    )

    try:
        result = pipeline.run_one_day(
            {
                "run_id": run_id,
                "mode": "capture",
                "entity_id": lei,
                "as_of": datetime.now(UTC).date().isoformat(),
                "accepted_context": {"lei": lei, "name": legal_name},
            }
        )
    except SourceRefused as refusal:
        return ResearchOutcome(
            name=name, run_id=run_id, outcome="refused", lei=lei, resolved_name=legal_name,
            failure_codes=(refusal.code,), detail=refusal.detail,
            telemetry={"wall_seconds": round(time.monotonic() - started, 3)},
        )
    except AdjudicationUnavailable as refusal:
        # ADR-0065: fail closed. Nothing is committed and nothing is simulated.
        return ResearchOutcome(
            name=name, run_id=run_id, outcome="adjudication_unavailable", lei=lei,
            resolved_name=legal_name, failure_codes=(refusal.code,), detail=refusal.detail,
            telemetry={"wall_seconds": round(time.monotonic() - started, 3)},
        )

    retained = sum(
        len(documents.get(identifier).content) for identifier in result.document_version_ids
    )
    return ResearchOutcome(
        name=name,
        run_id=run_id,
        outcome="committed" if result.fact_ids else "no_facts",
        lei=lei,
        resolved_name=legal_name,
        state=result.state,
        fact_ids=tuple(result.fact_ids),
        evidence_ids=tuple(result.evidence_ids),
        document_version_ids=tuple(result.document_version_ids),
        semantic_digest=result.semantic_digest,
        failure_codes=tuple(result.failure_codes),
        telemetry={
            "source_requests": 1 + len(result.document_version_ids),
            "documents_retained": len(result.document_version_ids),
            "bytes_retained": retained,
            "model_calls": 0,
            "facts_committed": len(result.fact_ids),
            "projection_checkpoint": result.projection_checkpoint,
            "wall_seconds": round(time.monotonic() - started, 3),
        },
    )


__all__ = ["ResearchOutcome", "research_name", "resolve_name"]
