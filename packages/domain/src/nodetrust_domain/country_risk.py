"""Explain country connections without turning connectivity into a sanctions conclusion."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any


def country_signals(
    entity_ref: str,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    ratings: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Bounded evidence paths. Country ratings belong to policy, never to accepted facts."""
    policy = {row["country_code"]: row for row in ratings}
    paths: dict[str, tuple[list[str], list[str]]] = {entity_ref: ([], [])}
    adjacency: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for edge in edges:
        if not edge.get("evidence_ids"):
            continue
        left, right = str(edge["from_entity_ref"]), str(edge["to_entity_ref"])
        # Designations and shared jurisdictions do not establish indirect commercial exposure.
        if (
            edge["predicate"] in {"HAS_COUNTRY_TIE", "DESIGNATED_BY"}
            or edge.get("predicate_category") == "Activities"
        ):
            continue
        adjacency.setdefault(left, []).append((right, edge))
        adjacency.setdefault(right, []).append((left, edge))
    queue = deque([entity_ref])
    while queue:
        current = queue.popleft()
        facts, evidence = paths[current]
        if len(facts) >= 2:
            continue
        for neighbour, edge in sorted(
            adjacency.get(current, []), key=lambda item: str(item[1]["fact_id"])
        ):
            if neighbour in paths:
                continue
            paths[neighbour] = (
                facts + [str(edge["fact_id"])],
                evidence + [str(x) for x in edge["evidence_ids"]],
            )
            queue.append(neighbour)
    ties: list[tuple[str, str, str, list[str], list[str]]] = []
    for node in nodes:
        # Legacy register context is explicitly sourced, but its precise basis may be unknown.
        code = str(node.get("jurisdiction") or "").upper()
        if len(code) == 2 and code.isascii() and code.isalpha() and node.get("label_evidence_id"):
            ties.append(
                (
                    str(node["entity_ref"]),
                    code,
                    "Recorded jurisdiction",
                    [],
                    [str(node["label_evidence_id"])],
                )
            )
    for edge in edges:
        q = edge.get("qualifiers") or {}
        if (
            edge["predicate"] == "HAS_COUNTRY_TIE"
            and q.get("country_code")
            and q.get("country_basis")
            and edge.get("evidence_ids")
        ):
            ties.append(
                (
                    str(edge["from_entity_ref"]),
                    q["country_code"],
                    q["country_basis"],
                    [str(edge["fact_id"])],
                    [str(x) for x in edge["evidence_ids"]],
                )
            )
    signals = []
    seen: set[tuple[str, str, str]] = set()
    for ref, code, basis, tie_facts, tie_evidence in ties:
        if ref not in paths or (ref, code, basis) in seen:
            continue
        seen.add((ref, code, basis))
        facts, evidence = paths[ref]
        rating = policy.get(code, {})
        signals.append(
            {
                "country_code": code,
                "level": rating.get("level", "unrated"),
                "reason": rating.get("reason", "No user rating configured"),
                "basis": basis,
                "connection": "direct" if ref == entity_ref else "indirect",
                "via_entity_ref": ref,
                "fact_ids": list(dict.fromkeys(facts + tie_facts)),
                "evidence_ids": list(dict.fromkeys(evidence + tie_evidence)),
            }
        )
    return sorted(
        signals, key=lambda s: (s["connection"], s["country_code"], s["via_entity_ref"], s["basis"])
    )
