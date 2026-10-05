"""Authoritative, indexed lookup for public completed citation chains."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID


class CitationChainIndex(Protocol):
    """The one keyed lookup required for a public citation-chain export."""

    def lookup_completed_citation_chain(
        self,
        citation_chain_id: str,
    ) -> Mapping[str, object] | None:
        """Return the retained chain projection for one chain identity, if known."""


class CitationChainNotCompletedError(RuntimeError):
    """A known citation chain is not yet eligible for public export."""


@dataclass(frozen=True, slots=True)
class CitationChainReadRepository:
    """Read a completed chain through its identity index, never a fact scan.

    The index remains the sole authority for chain identity.  In particular, this
    repository deliberately has no fact/version fallback: an audit URL denotes
    a completed retained chain, rather than a reconstructable query.
    """

    index: CitationChainIndex = field(repr=False)

    def get_completed_citation_chain(
        self,
        citation_chain_id: str,
    ) -> Mapping[str, object] | None:
        """Return one completed chain, ``None`` when its identity is unknown."""

        chain_id = _require_citation_chain_id(citation_chain_id)
        record = self.index.lookup_completed_citation_chain(chain_id)
        if record is None:
            return None
        _require_matching_completed_chain(record, citation_chain_id=chain_id)
        return record


def _require_citation_chain_id(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("citation_chain_id must be a UUID string")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError("citation_chain_id must be a UUID string") from error
    if str(parsed) != value:
        raise ValueError("citation_chain_id must use canonical UUID spelling")
    return value


def _require_matching_completed_chain(
    record: Mapping[str, object],
    *,
    citation_chain_id: str,
) -> None:
    if record.get("citation_chain_id") != citation_chain_id:
        raise RuntimeError("citation-chain index returned a mismatched chain identity")
    run = record.get("run")
    if not isinstance(run, Mapping) or run.get("status") != "completed":
        raise CitationChainNotCompletedError(
            "citation chain is known but has not completed public verification"
        )


__all__ = [
    "CitationChainIndex",
    "CitationChainNotCompletedError",
    "CitationChainReadRepository",
]
