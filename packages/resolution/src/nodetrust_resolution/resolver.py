"""Conservative, deterministic entity resolution.

The resolver deliberately keeps candidate retrieval separate from identity decisions.
Contextual signals can make a record worth comparing, but only evidence-backed strong
identifiers can establish a merge or a distinct outcome.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from typing import cast
from uuid import UUID, uuid5

from .aliases import transliteration_key
from .candidates import stable_candidate_ids
from .merge import reversible_snapshot as snapshot_for_merge

CandidateRetriever = Callable[[Mapping[str, object], Sequence[Mapping[str, object]]], Iterable[str]]

_ENTITY_FIELDS = frozenset(
    {
        "entity_ref",
        "entity_kind",
        "identity_state",
        "display_name",
        "identifiers",
        "domains",
        "jurisdiction",
        "organization_ref",
        "role",
        "valid_from",
        "valid_to",
        "naming_evidence_ids",
        "aliases",
    }
)
_IDENTIFIER_FIELDS = frozenset({"namespace", "value", "jurisdiction", "evidence_id"})
_ALIAS_FIELDS = frozenset({"text", "script", "language", "evidence_id"})
_DECISION_NAMESPACE = UUID("8f092177-99fa-5b31-a24c-c7e39a7f45bf")


@dataclass(frozen=True, slots=True, order=True)
class _IdentifierKey:
    namespace: str
    value: str
    jurisdiction: str

    def signal_value(self) -> str:
        """Return an unambiguous, stable rendering for the public signal."""
        return json.dumps(
            {
                "jurisdiction": self.jurisdiction,
                "namespace": self.namespace,
                "value": self.value,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )


@dataclass(frozen=True, slots=True, order=True)
class _Identifier:
    namespace: str
    value: str
    jurisdiction: str
    evidence_id: str

    def key(self) -> _IdentifierKey:
        """Separate identity comparison from the evidence-bearing observation."""
        return _IdentifierKey(
            namespace=self.namespace,
            value=self.value,
            jurisdiction=self.jurisdiction,
        )


@dataclass(frozen=True, slots=True)
class _Alias:
    text: str
    script: str
    language: str
    evidence_id: str

    def transliteration_key(self) -> str:
        return transliteration_key(
            text=self.text,
            language=self.language,
            script=self.script,
        )


@dataclass(frozen=True, slots=True)
class _Entity:
    raw: dict[str, object]
    entity_ref: str
    entity_kind: str
    identity_state: str
    display_name: str | None
    identifiers: tuple[_Identifier, ...]
    domains: tuple[str, ...]
    jurisdiction: str | None
    naming_evidence_ids: tuple[str, ...]
    aliases: tuple[_Alias, ...]


class Resolver:
    """Resolve pairs without acquiring storage, network, or model capabilities."""

    def __init__(self, *, candidate_retriever: CandidateRetriever | None = None) -> None:
        if candidate_retriever is not None and not callable(candidate_retriever):
            raise TypeError("candidate_retriever must be callable or None")
        self._candidate_retriever = candidate_retriever

    def candidates(
        self,
        subject: Mapping[str, object],
        population: Sequence[Mapping[str, object]],
    ) -> tuple[str, ...]:
        """Return stable candidate references; candidate scores never decide identity."""
        validated_subject = _validate_entity(subject, label="subject")
        validated_population = tuple(
            _validate_entity(candidate, label=f"population[{index}]")
            for index, candidate in enumerate(population)
        )
        population_refs = {candidate.entity_ref for candidate in validated_population}

        candidate_refs = {
            candidate.entity_ref
            for candidate in validated_population
            if candidate.entity_ref != validated_subject.entity_ref
            and _shared_identifiers(validated_subject, candidate)
        }

        if self._candidate_retriever is not None:
            retrieved = self._candidate_retriever(
                deepcopy(validated_subject.raw),
                tuple(deepcopy(candidate.raw) for candidate in validated_population),
            )
            if isinstance(retrieved, (str, bytes)):
                raise ValueError("candidate_retriever must return an iterable of references")
            for candidate_ref in retrieved:
                if not isinstance(candidate_ref, str):
                    raise ValueError("candidate references must be strings")
                if (
                    candidate_ref in population_refs
                    and candidate_ref != validated_subject.entity_ref
                ):
                    candidate_refs.add(candidate_ref)
        else:
            candidate_refs.update(
                candidate.entity_ref
                for candidate in validated_population
                if candidate.entity_ref != validated_subject.entity_ref
                and _is_contextual_candidate(validated_subject, candidate)
            )

        return stable_candidate_ids(candidate_refs)

    def transliteration_key(self, *, text: str, language: str, script: str) -> str:
        """Return the stable M4 transliteration key for a recorded alias."""
        return transliteration_key(text=text, language=language, script=script)

    def resolve(
        self,
        left: Mapping[str, object],
        right: Mapping[str, object],
        *,
        evidence_ids: Sequence[str],
        decided_at: str,
        decider_version: str,
    ) -> dict[str, object]:
        """Return one closed ResolutionDecision boundary."""
        validated_left = _validate_entity(left, label="left")
        validated_right = _validate_entity(right, label="right")
        validated_evidence = _validate_uuid_sequence(evidence_ids, label="evidence_ids")
        _validate_timestamp(decided_at)
        _require_nonblank(decider_version, label="decider_version")

        shared = _shared_identifiers(validated_left, validated_right)
        conflicts = _conflicting_identifier_scopes(validated_left, validated_right)
        shared_evidence = _evidence_for_shared_identifiers(
            validated_left,
            validated_right,
            shared,
        )
        conflict_evidence = _evidence_for_conflicting_scopes(
            validated_left,
            validated_right,
            conflicts,
        )
        placeholder_promotion = _is_placeholder_promotion(validated_left, validated_right)
        naming_evidence = _placeholder_naming_evidence(
            validated_left,
            validated_right,
        )
        promotion_evidence = tuple(sorted(set(shared_evidence).union(naming_evidence)))
        shared_alias_evidence = _matching_alias_evidence(validated_left, validated_right)

        outcome = "abstain"
        method = "contextual"
        abstain_reason: str | None = "insufficient identity evidence"
        promotes_placeholder = False

        if placeholder_promotion:
            if (
                shared
                and naming_evidence
                and not conflicts
                and set(promotion_evidence).issubset(validated_evidence)
            ):
                outcome = "merge"
                method = "strong_identifier"
                abstain_reason = None
                promotes_placeholder = True
            elif not naming_evidence or not set(naming_evidence).issubset(validated_evidence):
                abstain_reason = "placeholder promotion requires naming evidence"
            else:
                abstain_reason = "placeholder promotion requires exact observation evidence"
        elif shared and not conflicts:
            if _exactly_covers(validated_evidence, shared_evidence):
                outcome = "merge"
                method = "strong_identifier"
                abstain_reason = None
            else:
                abstain_reason = "shared strong identifier requires exact evidence"
        elif shared_alias_evidence and _exactly_covers(validated_evidence, shared_alias_evidence):
            outcome = "merge"
            method = "contextual"
            abstain_reason = None
        elif conflicts and not shared:
            if _exactly_covers(validated_evidence, conflict_evidence):
                outcome = "distinct"
                method = "strong_identifier"
                abstain_reason = None
            else:
                abstain_reason = "conflicting strong identifiers require exact evidence"
        elif shared and conflicts:
            abstain_reason = "conflicting strong identifiers require review"

        signals = _signals(validated_left, validated_right, shared)
        reversible_snapshot: dict[str, object] | None = None
        if outcome == "merge":
            reversible_snapshot = snapshot_for_merge(validated_left.raw, validated_right.raw)

        decision_without_id: dict[str, object] = {
            "left_ref": validated_left.entity_ref,
            "right_ref": validated_right.entity_ref,
            "outcome": outcome,
            "method": method,
            "evidence_ids": list(validated_evidence),
            "signals": signals,
            "abstain_reason": abstain_reason,
            "promotes_placeholder": promotes_placeholder,
            "reversible_snapshot": reversible_snapshot,
            "decided_at": decided_at,
            "decider_version": decider_version,
        }
        identity_material = {
            "decision": decision_without_id,
            "left_record": validated_left.raw,
            "right_record": validated_right.raw,
        }
        decision_id = str(
            uuid5(
                _DECISION_NAMESPACE,
                json.dumps(
                    identity_material,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            )
        )
        return {"decision_id": decision_id, **decision_without_id}


def _validate_entity(entity: Mapping[str, object], *, label: str) -> _Entity:
    if not isinstance(entity, Mapping):
        raise ValueError(f"{label} must be an identity mapping")
    fields = set(entity)
    if fields not in {_ENTITY_FIELDS, _ENTITY_FIELDS - {"aliases"}}:
        missing = sorted(_ENTITY_FIELDS - fields)
        unknown = sorted(str(field) for field in fields - _ENTITY_FIELDS)
        raise ValueError(
            f"{label} identity fields are closed; missing={missing}, unknown={unknown}"
        )

    entity_ref = _validate_uuid(entity["entity_ref"], label=f"{label}.entity_ref")
    entity_kind = _require_nonblank(entity["entity_kind"], label=f"{label}.entity_kind")
    if entity_kind not in {"organization", "person"}:
        raise ValueError(f"{label}.entity_kind is outside the M1 identity roster")
    identity_state = _require_nonblank(entity["identity_state"], label=f"{label}.identity_state")
    if identity_state not in {"candidate", "placeholder", "resolved"}:
        raise ValueError(f"{label}.identity_state is outside the M1 identity roster")
    display_name = _optional_nonblank(entity["display_name"], label=f"{label}.display_name")
    if identity_state == "placeholder" and display_name is not None:
        raise ValueError(f"{label} placeholder cannot claim a known display name")
    if identity_state != "placeholder" and display_name is None:
        raise ValueError(f"{label} non-placeholder requires a display name")

    identifier_values = _require_sequence(entity["identifiers"], label=f"{label}.identifiers")
    identifiers = tuple(
        _validate_identifier(value, label=f"{label}.identifiers[{index}]")
        for index, value in enumerate(identifier_values)
    )

    domain_values = _require_sequence(entity["domains"], label=f"{label}.domains")
    domains = tuple(
        _require_nonblank(value, label=f"{label}.domains[{index}]")
        for index, value in enumerate(domain_values)
    )
    jurisdiction = _optional_nonblank(entity["jurisdiction"], label=f"{label}.jurisdiction")

    organization_ref = entity["organization_ref"]
    if organization_ref is not None:
        _validate_uuid(organization_ref, label=f"{label}.organization_ref")
    _optional_nonblank(entity["role"], label=f"{label}.role")
    _optional_nonblank(entity["valid_from"], label=f"{label}.valid_from")
    _optional_nonblank(entity["valid_to"], label=f"{label}.valid_to")

    naming_values = _require_sequence(
        entity["naming_evidence_ids"], label=f"{label}.naming_evidence_ids"
    )
    naming_evidence_ids = tuple(
        _validate_uuid(value, label=f"{label}.naming_evidence_ids[{index}]")
        for index, value in enumerate(naming_values)
    )
    alias_values = _require_sequence(entity.get("aliases", ()), label=f"{label}.aliases")
    aliases = tuple(
        _validate_alias(value, label=f"{label}.aliases[{index}]")
        for index, value in enumerate(alias_values)
    )

    raw = deepcopy(dict(entity))
    return _Entity(
        raw=raw,
        entity_ref=entity_ref,
        entity_kind=entity_kind,
        identity_state=identity_state,
        display_name=display_name,
        identifiers=identifiers,
        domains=domains,
        jurisdiction=jurisdiction,
        naming_evidence_ids=naming_evidence_ids,
        aliases=aliases,
    )


def _validate_identifier(value: object, *, label: str) -> _Identifier:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} identifier must be a mapping")
    fields = set(value)
    if fields != _IDENTIFIER_FIELDS:
        missing = sorted(_IDENTIFIER_FIELDS - fields)
        unknown = sorted(str(field) for field in fields - _IDENTIFIER_FIELDS)
        raise ValueError(
            f"{label} identifier fields are closed; missing={missing}, unknown={unknown}"
        )
    return _Identifier(
        namespace=_require_nonblank(value["namespace"], label=f"{label}.namespace"),
        value=_require_nonblank(value["value"], label=f"{label}.value"),
        jurisdiction=_require_nonblank(value["jurisdiction"], label=f"{label}.jurisdiction"),
        evidence_id=_validate_uuid(value["evidence_id"], label=f"{label}.evidence_id"),
    )


def _validate_alias(value: object, *, label: str) -> _Alias:
    if not isinstance(value, Mapping) or set(value) != _ALIAS_FIELDS:
        raise ValueError(f"{label} alias fields must match DOM-006 exactly")
    return _Alias(
        text=_require_nonblank(value["text"], label=f"{label}.text"),
        script=_require_nonblank(value["script"], label=f"{label}.script"),
        language=_require_nonblank(value["language"], label=f"{label}.language"),
        evidence_id=_validate_uuid(value["evidence_id"], label=f"{label}.evidence_id"),
    )


def _require_nonblank(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _optional_nonblank(value: object, *, label: str) -> str | None:
    if value is None:
        return None
    return _require_nonblank(value, label=label)


def _require_sequence(value: object, *, label: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{label} must be an array")
    return cast(Sequence[object], value)


def _validate_uuid(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a UUID string")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError(f"{label} must be a UUID string") from error
    if str(parsed) != value:
        raise ValueError(f"{label} must be a canonical UUID string")
    return value


def _validate_uuid_sequence(value: object, *, label: str) -> tuple[str, ...]:
    values = _require_sequence(value, label=label)
    canonical = {
        _validate_uuid(item, label=f"{label}[{index}]") for index, item in enumerate(values)
    }
    return tuple(sorted(canonical))


def _validate_timestamp(value: object) -> None:
    timestamp = _require_nonblank(value, label="decided_at")
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError as error:
        raise ValueError("decided_at must be an RFC 3339 timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("decided_at must include a timezone offset")


def _shared_identifiers(left: _Entity, right: _Entity) -> tuple[_IdentifierKey, ...]:
    left_keys = {identifier.key() for identifier in left.identifiers}
    right_keys = {identifier.key() for identifier in right.identifiers}
    return tuple(sorted(left_keys.intersection(right_keys)))


def _conflicting_identifier_scopes(left: _Entity, right: _Entity) -> tuple[tuple[str, str], ...]:
    left_values = _identifier_values_by_scope(left.identifiers)
    right_values = _identifier_values_by_scope(right.identifiers)
    return tuple(
        sorted(
            scope
            for scope in left_values.keys() & right_values.keys()
            if left_values[scope].isdisjoint(right_values[scope])
        )
    )


def _identifier_values_by_scope(
    identifiers: Sequence[_Identifier],
) -> dict[tuple[str, str], set[str]]:
    values: dict[tuple[str, str], set[str]] = {}
    for identifier in identifiers:
        scope = (identifier.namespace, identifier.jurisdiction)
        values.setdefault(scope, set()).add(identifier.value)
    return values


def _evidence_for_shared_identifiers(
    left: _Entity,
    right: _Entity,
    shared: Sequence[_IdentifierKey],
) -> tuple[str, ...]:
    shared_keys = set(shared)
    return tuple(
        sorted(
            {
                identifier.evidence_id
                for identifier in (*left.identifiers, *right.identifiers)
                if identifier.key() in shared_keys
            }
        )
    )


def _evidence_for_conflicting_scopes(
    left: _Entity,
    right: _Entity,
    conflicts: Sequence[tuple[str, str]],
) -> tuple[str, ...]:
    conflicting_scopes = set(conflicts)
    return tuple(
        sorted(
            {
                identifier.evidence_id
                for identifier in (*left.identifiers, *right.identifiers)
                if (identifier.namespace, identifier.jurisdiction) in conflicting_scopes
            }
        )
    )


def _is_placeholder_promotion(left: _Entity, right: _Entity) -> bool:
    left_placeholder = left.identity_state == "placeholder"
    right_placeholder = right.identity_state == "placeholder"
    return (
        left_placeholder != right_placeholder
        and (right.display_name if left_placeholder else left.display_name) is not None
    )


def _placeholder_naming_evidence(left: _Entity, right: _Entity) -> tuple[str, ...]:
    if left.identity_state == "placeholder" and right.identity_state != "placeholder":
        return left.naming_evidence_ids
    if right.identity_state == "placeholder" and left.identity_state != "placeholder":
        return right.naming_evidence_ids
    return ()


def _matching_alias_evidence(left: _Entity, right: _Entity) -> tuple[str, ...]:
    """Return evidence for cross-entity aliases with the same deterministic key."""
    left_by_key = {alias.transliteration_key(): alias for alias in left.aliases}
    right_by_key = {alias.transliteration_key(): alias for alias in right.aliases}
    shared_keys = left_by_key.keys() & right_by_key.keys()
    return tuple(
        sorted(
            {
                alias.evidence_id
                for key in shared_keys
                for alias in (left_by_key[key], right_by_key[key])
            }
        )
    )


def _exactly_covers(
    supplied: Sequence[str],
    required: Sequence[str],
) -> bool:
    return tuple(supplied) == tuple(sorted(set(required)))


def _signals(
    left: _Entity,
    right: _Entity,
    shared: Sequence[_IdentifierKey],
) -> dict[str, object]:
    jurisdiction_match: bool | None = None
    if left.jurisdiction is not None and right.jurisdiction is not None:
        jurisdiction_match = left.jurisdiction == right.jurisdiction

    shared_domain: bool | None = None
    if left.domains and right.domains:
        left_domains = {_normalize_domain(domain) for domain in left.domains}
        right_domains = {_normalize_domain(domain) for domain in right.domains}
        shared_domain = bool(left_domains.intersection(right_domains))

    name_similarity: float | None = None
    if left.display_name is not None and right.display_name is not None:
        name_similarity = SequenceMatcher(
            None,
            _normalize_name(left.display_name),
            _normalize_name(right.display_name),
            autojunk=False,
        ).ratio()

    return {
        "shared_strong_identifier": shared[0].signal_value() if shared else None,
        "jurisdiction_match": jurisdiction_match,
        "incorporation_date_match": None,
        "officer_overlap": None,
        "address_match": None,
        "temporal_plausible": None,
        "name_similarity": name_similarity,
        "shared_domain": shared_domain,
    }


def _is_contextual_candidate(left: _Entity, right: _Entity) -> bool:
    if left.domains and right.domains:
        if {_normalize_domain(value) for value in left.domains}.intersection(
            _normalize_domain(value) for value in right.domains
        ):
            return True
    if left.display_name is None or right.display_name is None:
        return False
    return (
        SequenceMatcher(
            None,
            _normalize_name(left.display_name),
            _normalize_name(right.display_name),
            autojunk=False,
        ).ratio()
        >= 0.75
    )


def _normalize_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _transliteration_key(*, text: str, language: str, script: str) -> str:
    """Small pinned Cyrillic profile; unsupported scripts retain normalized text.

    The profile is deliberately explicit rather than a fuzzy transliterator: candidate
    generation needs stable keys, while identity decisions still require evidence.
    """
    _require_nonblank(text, label="alias text")
    _require_nonblank(language, label="alias language")
    _require_nonblank(script, label="alias script")
    if script != "Cyrl":
        return " ".join(unicodedata.normalize("NFKC", text).split())
    table = {
        "А": "A", "а": "a", "Б": "B", "б": "b", "В": "V", "в": "v", "Г": "G", "г": "g", "Д": "D", "д": "d", "Е": "E", "е": "e", "Ё": "Yo", "ё": "yo", "Ж": "Zh", "ж": "zh", "З": "Z", "з": "z", "И": "I", "и": "i", "Й": "y", "й": "y", "К": "K", "к": "k", "Л": "L", "л": "l", "М": "M", "м": "m", "Н": "N", "н": "n", "О": "O", "о": "o", "П": "P", "п": "p", "Р": "R", "р": "r", "С": "S", "с": "s", "Т": "T", "т": "t", "У": "U", "у": "u", "Ф": "F", "ф": "f", "Х": "Kh", "х": "kh", "Ц": "Ts", "ц": "ts", "Ч": "Ch", "ч": "ch", "Ш": "Sh", "ш": "sh", "Щ": "Shch", "щ": "shch", "Ъ": "", "ъ": "", "Ы": "y", "ы": "y", "Ь": "", "ь": "", "Э": "E", "э": "e", "Ю": "Yu", "ю": "yu", "Я": "Ya", "я": "ya",
    }
    rendered = "".join(table.get(character, character) for character in text)
    return " ".join(rendered.split())


def _normalize_domain(value: str) -> str:
    return value.casefold().rstrip(".")
