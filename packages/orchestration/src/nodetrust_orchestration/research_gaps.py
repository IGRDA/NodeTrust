"""Bounded research objectives derived from adjudication, never acceptance decisions."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

VERSION = "evidence-gaps-3"
LEGACY_PREFIX = "Find the missing evidence for this database proposal."
GUIDANCE = {
    "entity_resolution_required": (
        "Identify the parties in the relationship",
        "Find a self-contained primary-source passage naming both parties and their relationship. "
        "For a person's role, prefer the individual's official biography over a short leadership card. "
        "Collect public identifiers when available; do not invent them or merge namesakes. "
        "Keep names exactly as the source states them.",
    ),
    "unsupported_by_cited_span": (
        "Find a passage that supports the whole claim",
        "Find an exact, contiguous passage supporting the parties, relationship and any qualifiers. "
        "Do not repeat the same short quote or infer an organization from a website domain. "
        "Correct or withdraw the prior claim if the source does not support it.",
    ),
    "conflicting_independent_evidence": (
        "Explain conflicting evidence",
        "Compare original publications, organizations, role scopes and effective dates. "
        "Seek an independent primary source. Preserve unresolved contradictions.",
    ),
    "insufficient_independent_evidence": (
        "Find independent corroboration",
        "Find another original publisher or official register supporting the claim. "
        "A second page from the same publisher or a syndicated copy is not independent evidence.",
    ),
}


def original_question(question: str) -> str:
    """Read old nested follow-ups without putting their serialized metadata into searches."""
    for _ in range(12):
        if not question.startswith(LEGACY_PREFIX):
            break
        try:
            context = json.loads(question.partition("\n")[2])
            nested = context["question"]
        except (ValueError, KeyError, TypeError):
            break
        if not isinstance(nested, str) or nested == question:
            break
        question = nested
    return question.removeprefix("Find stronger evidence: ").strip()[:4000]


def research_objectives(
    decisions: Sequence[Mapping[str, Any]],
    findings: Sequence[Mapping[str, Any]],
    evidence_ids: Mapping[int, str],
) -> list[dict[str, Any]]:
    objectives: list[dict[str, Any]] = []
    for decision in decisions[:25]:
        codes = [str(code) for code in decision.get("reason_codes", [])]
        refs = decision.get("evidence_assessment", {}).get("evidence_refs", [])
        relevant = [
            dict(finding) for i, finding in enumerate(findings) if evidence_ids.get(i) in refs
        ]
        # Older receipts may have no evidence references; keep context, never guess a claim mapping.
        if not relevant:
            relevant = [dict(finding) for finding in findings[:10]]
        title, instruction = next(
            (GUIDANCE[code] for code in codes if code in GUIDANCE),
            (
                "Find stronger evidence",
                "Investigate the stated evidence gap using original sources. "
                "Report the remaining limitation if it cannot be resolved; do not repeat unsupported assertions.",
            ),
        )
        relevant = [
            {key: value for key, value in finding.items() if key in {"statement", "quote", "url"}}
            for finding in relevant
        ]
        objectives.append(
            {
                "id": f"gap-{len(objectives) + 1}",
                "title": title,
                "instruction": instruction,
                "reason_codes": codes,
                "findings": relevant,
            }
        )
    return objectives
