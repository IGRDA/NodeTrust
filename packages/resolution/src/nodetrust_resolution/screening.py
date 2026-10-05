"""Conservative row-by-row identity resolution for SCREEN inputs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

_STRONG_NAMESPACES = frozenset({"lei", "registry", "cik", "uscc"})


def resolve_screen_list(
    *,
    items: Sequence[Mapping[str, object]],
    candidates: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Resolve each input independently and preserve every abstention.

    A shared evidenced strong identifier can authorize a merge. Names merely retrieve
    candidates: a unique name-only candidate is still an abstention, never a merge.
    """

    result: list[dict[str, object]] = []
    review_case_row_ids: list[str] = []
    for index, item in enumerate(items):
        row_id = _row_id(item, index)
        name = item.get("name")
        identifiers = _identifiers(item.get("identifiers"))
        if not isinstance(name, str) or not name.strip():
            result.append({"row_id": row_id, "decision": "invalid", "reason": "missing_identity_input"})
            continue
        strong_matches = _strong_matches(identifiers, candidates)
        if len(strong_matches) == 1:
            candidate = strong_matches[0]
            entity_id = candidate.get("entity_id")
            if isinstance(entity_id, str) and entity_id:
                result.append(
                    {
                        "row_id": row_id,
                        "decision": "merge",
                        "entity_id": entity_id,
                        "evidence_ids": list(_evidence_ids(candidate)),
                    }
                )
                continue
        name_matches = _name_matches(name, candidates)
        reason = "ambiguous" if len(strong_matches) > 1 or len(name_matches) > 1 else "unmatched"
        if len(name_matches) == 1 and not identifiers:
            reason = "name_only"
        result.append({"row_id": row_id, "decision": "abstain", "reason": reason})
        if reason in {"ambiguous", "unmatched"}:
            review_case_row_ids.append(row_id)
    return {
        "results": result,
        "review_case_row_ids": review_case_row_ids,
        "created_entity_ids": [],
        "merge_pairs": [],
    }


def _row_id(item: Mapping[str, object], index: int) -> str:
    row_id = item.get("row_id")
    return row_id if isinstance(row_id, str) and row_id else f"row-{index}"


def _identifiers(value: object) -> tuple[tuple[str, str], ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        return ()
    identifiers: list[tuple[str, str]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        namespace, identifier = item.get("namespace"), item.get("value")
        if isinstance(namespace, str) and isinstance(identifier, str) and identifier:
            identifiers.append((namespace.casefold(), identifier.casefold()))
    return tuple(identifiers)


def _strong_matches(
    identifiers: Sequence[tuple[str, str]], candidates: Sequence[Mapping[str, object]]
) -> tuple[Mapping[str, object], ...]:
    strong_identifiers = {
        identifier for identifier in identifiers if identifier[0] in _STRONG_NAMESPACES
    }
    if not strong_identifiers:
        return ()
    return tuple(
        candidate
        for candidate in candidates
        if strong_identifiers.intersection(_identifiers(candidate.get("identifiers")))
    )


def _name_matches(name: str, candidates: Sequence[Mapping[str, object]]) -> tuple[Mapping[str, object], ...]:
    needle = " ".join(name.casefold().split())
    matches: list[Mapping[str, object]] = []
    for candidate in candidates:
        candidate_name = candidate.get("name")
        if isinstance(candidate_name, str) and " ".join(candidate_name.casefold().split()) == needle:
            matches.append(candidate)
    return tuple(matches)


def _evidence_ids(candidate: Mapping[str, object]) -> tuple[str, ...]:
    value = candidate.get("evidence_ids")
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        return ()
    return tuple(item for item in value if isinstance(item, str))
