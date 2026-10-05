"""Deterministic structured GLEIF extraction for the credential-free MVP path."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

_UNKNOWN_PERCENTAGE = "GLEIF relationship records do not publish an ownership percentage."

# GLEIF's own name-type vocabulary, mapped onto CTR-002's alias types.
# `003` typed every `otherNames` entry as `trade_name`, which silently turned former legal names
# into trading names and broke BEH-039's former-name search case.
_OTHER_NAME_TYPES: Final[Mapping[str, str]] = {
    "PREVIOUS_LEGAL_NAME": "former_name",
    "TRADING_OR_OPERATING_NAME": "trade_name",
    "ALTERNATIVE_LANGUAGE_LEGAL_NAME": "local_language",
    "ALTERNATIVE_LANGUAGE_TRADING_OR_OPERATING_NAME": "local_language",
    "PREFERRED_ASCII_TRANSLITERATED_LEGAL_NAME": "transliteration",
    "AUTO_ASCII_TRANSLITERATED_LEGAL_NAME": "transliteration",
    "NON_LATIN_TRANSLITERATED_LEGAL_NAME": "transliteration",
    "LEGAL_NAME": "legal_name",
}

# ISO 15924 codes for the scripts a global register actually produces, in check order.
# The database CHECK is `^[A-Za-z]{4}$`, and a Cyrillic name stored as `Latn` is simply false.
_SCRIPT_RANGES: Final[tuple[tuple[str, tuple[tuple[int, int], ...]], ...]] = (
    ("Hani", ((0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0xF900, 0xFAFF))),
    ("Jpan", ((0x3040, 0x309F), (0x30A0, 0x30FF))),
    ("Hang", ((0xAC00, 0xD7AF), (0x1100, 0x11FF))),
    ("Cyrl", ((0x0400, 0x04FF), (0x0500, 0x052F))),
    ("Arab", ((0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF))),
    ("Hebr", ((0x0590, 0x05FF),)),
    ("Grek", ((0x0370, 0x03FF), (0x1F00, 0x1FFF))),
    ("Thai", ((0x0E00, 0x0E7F),)),
    ("Deva", ((0x0900, 0x097F),)),
    ("Latn", ((0x0041, 0x005A), (0x0061, 0x007A), (0x00C0, 0x024F))),
)


def _script_of(text: str) -> str:
    """Deterministically name the dominant script of a label.

    Counts characters per script and returns the most frequent, so a mostly-Cyrillic name
    containing Latin punctuation or a company-form suffix is still `Cyrl`. A label with no
    cased letters at all (digits, symbols) is `Zyyy`, ISO 15924's "undetermined" — which is
    honest, where defaulting to `Latn` would not be.
    """

    counts: dict[str, int] = {}
    for character in text:
        codepoint = ord(character)
        for script, ranges in _SCRIPT_RANGES:
            if any(low <= codepoint <= high for low, high in ranges):
                counts[script] = counts.get(script, 0) + 1
                break
    if not counts:
        return "Zyyy"
    return max(sorted(counts), key=lambda script: counts[script])


@dataclass(frozen=True, slots=True)
class ChildRecord:
    """One LEI record as it arrived, addressed inside its own retained page."""

    lei: str
    document: bytes
    pointer: str


@dataclass(frozen=True, slots=True)
class TraversalResult:
    """The bounded outcome of a Level-2 walk."""

    records: tuple[ChildRecord, ...]
    truncated: bool


def _page_records(page: bytes) -> tuple[list[tuple[str, str]], bool]:
    """Return `(lei, pointer)` for each record on a page, and whether another page follows."""

    try:
        parsed = json.loads(page)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return [], False
    if not isinstance(parsed, Mapping):
        return [], False
    rows = parsed.get("data")
    if not isinstance(rows, list):
        return [], False
    records: list[tuple[str, str]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            continue
        lei = row.get("id")
        if isinstance(lei, str) and len(lei) == 20:
            records.append((lei, f"/data/{index}"))
    links = parsed.get("links")
    has_next = isinstance(links, Mapping) and isinstance(links.get("next"), str)
    return records, has_next


def traverse_children(
    root_lei: str,
    *,
    fetch_page: Callable[[str, str, int], bytes | None],
    relations: Sequence[str],
    depth: int,
    budget: int,
) -> TraversalResult:
    """Walk GLEIF Level-2 children breadth-first under a depth and node budget.

    Children arrive as complete LEI records embedded in the parent's page, so no per-child
    request is made and the retained document for a child is the verbatim page it arrived on.
    `ChildRecord.pointer` addresses the child inside that page, which keeps every extracted
    span resolvable in bytes we actually retained.

    The budget is load-bearing rather than defensive: HSBC Holdings alone reports 465 ultimate
    children, so an unbounded walk would decide the corpus size by accident.
    """

    records: list[ChildRecord] = []
    visited: set[str] = {root_lei}
    frontier: list[str] = [root_lei]
    truncated = False

    for _ in range(max(depth, 0)):
        if not frontier or truncated:
            break
        next_frontier: list[str] = []
        for lei in frontier:
            for relation in relations:
                page_number = 1
                while True:
                    page = fetch_page(lei, relation, page_number)
                    if page is None:
                        # One relation, or one page, failing must not abort the root.
                        break
                    found, has_next = _page_records(page)
                    for child_lei, pointer in found:
                        if child_lei in visited:
                            continue
                        if len(records) >= budget:
                            truncated = True
                            break
                        visited.add(child_lei)
                        records.append(ChildRecord(lei=child_lei, document=page, pointer=pointer))
                        next_frontier.append(child_lei)
                    if truncated or not has_next:
                        break
                    if len(records) >= budget:
                        # The budget is met and the register says more exist, so the result is
                        # genuinely truncated. Fetching another page would cost a request whose
                        # every record we would immediately discard.
                        truncated = True
                        break
                    page_number += 1
                if truncated:
                    break
            if truncated:
                break
        frontier = next_frontier

    return TraversalResult(records=tuple(records), truncated=truncated)


def address_key(address: Mapping[str, object]) -> str:
    """A deterministic identity for a postal address.

    Two companies registered at one address must produce **one** `Address` node with two edges,
    not two nodes — shared addresses are one of the few genuinely interesting structures GLEIF
    gives away for free, and they only appear if the key collapses formatting noise.
    """

    def normalise(value: object) -> str:
        if not isinstance(value, str):
            return ""
        folded = "".join(character if character.isalnum() else " " for character in value.upper())
        return " ".join(folded.split())

    lines = address.get("addressLines")
    line_text = " ".join(normalise(line) for line in lines) if isinstance(lines, list) else ""
    parts = (
        " ".join(line_text.split()),
        normalise(address.get("city")),
        normalise(address.get("region")),
        normalise(address.get("country")),
        normalise(address.get("postalCode")),
    )
    return "|".join(parts)


def _object(value: object, *, label: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"GLEIF {label} is not an object")
    return cast(Mapping[str, object], value)


def _pointer_value(root: Mapping[str, object], pointer: str) -> object:
    value: object = root
    for token in pointer.removeprefix("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, Mapping):
            value = value[token]
        elif isinstance(value, list):
            value = value[int(token)]
        else:
            raise ValueError(f"GLEIF pointer {pointer} does not resolve")
    return value


def _span(document: bytes, root: Mapping[str, object], pointer: str) -> dict[str, int]:
    value = _pointer_value(root, pointer)
    encoded_variants = (
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        json.dumps(value, ensure_ascii=True, separators=(",", ":")).replace("/", r"\/").encode("utf-8"),
    )
    encoded = next((candidate for candidate in encoded_variants if document.find(candidate) >= 0), None)
    if encoded is None:
        raise ValueError(f"GLEIF pointer {pointer} has no exact retained byte span")
    start = document.find(encoded)
    if start < 0:
        raise ValueError(f"GLEIF pointer {pointer} has no exact retained byte span")
    return {"start": start, "end": start + len(encoded)}


def _address_label(address: Mapping[str, object]) -> str:
    """A human display name for an Address node. INV-105 applies: a node needs a readable label."""

    lines = address.get("addressLines")
    parts: list[str] = []
    if isinstance(lines, list):
        parts.extend(line.strip() for line in lines if isinstance(line, str) and line.strip())
    for field in ("city", "region", "postalCode", "country"):
        value = address.get(field)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return ", ".join(parts)


def _addresses(
    entity: Mapping[str, object], root: Mapping[str, object], document: bytes, *, record_pointer: str
) -> list[dict[str, object]]:
    """Extract every address GLEIF publishes, each with the predicate that reaches it."""

    emitted: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()

    def append(address: object, pointer: str, predicate: str) -> None:
        if not isinstance(address, Mapping):
            return
        country = address.get("country")
        if not isinstance(country, str) or not country.strip():
            return
        label = _address_label(address)
        if not label:
            return
        key = address_key(address)
        if (key, predicate) in seen:
            return
        seen.add((key, predicate))
        lines = address.get("addressLines")
        emitted.append(
            {
                "address_key": key,
                "predicate": predicate,
                "label": label,
                "lines": [line for line in lines if isinstance(line, str)] if isinstance(lines, list) else [],
                "city": address.get("city"),
                "region": address.get("region"),
                "country": country,
                "postal_code": address.get("postalCode"),
                "language": address.get("language"),
                "pointer": pointer,
                "span": _span(document, root, pointer),
            }
        )

    append(entity.get("legalAddress"), f"{record_pointer}/attributes/entity/legalAddress", "REGISTERED_AT")
    append(
        entity.get("headquartersAddress"),
        f"{record_pointer}/attributes/entity/headquartersAddress",
        "HEADQUARTERED_AT",
    )
    others = entity.get("otherAddresses")
    if isinstance(others, list):
        for index, other in enumerate(others):
            append(other, f"{record_pointer}/attributes/entity/otherAddresses/{index}", "HAS_ADDRESS")
    return emitted


def _parent_relationship(
    root: Mapping[str, object], document: bytes, *, relationship_name: str, predicate: str, lei: str,
    record_pointer: str = "/data"
) -> dict[str, object] | None:
    pointer = f"{record_pointer}/relationships/{relationship_name}/links/lei-record"
    try:
        locator = _pointer_value(root, pointer)
    except (KeyError, ValueError):
        return None
    if not isinstance(locator, str) or not locator.startswith("https://api.gleif.org/api/v1/lei-records/"):
        return None
    return {
        "subject_lei": lei,
        "parent_resource_url": locator,
        "predicate": predicate,
        "pointer": pointer,
        "span": _span(document, root, pointer),
        "percentage_unknown_reason": _UNKNOWN_PERCENTAGE,
    }


def _identifiers(
    lei: str, entity: Mapping[str, object], root: Mapping[str, object], document: bytes, *, record_pointer: str
) -> list[dict[str, object]]:
    """Registration identifiers, so pasting a company number or an LEI finds the company."""

    emitted: list[dict[str, object]] = []
    # GLEIF publishes the LEI at both `/data/id` and `/data/attributes/lei`; a retained response
    # need only carry one of them, so take the first that actually resolves rather than assuming.
    for pointer in (f"{record_pointer}/attributes/lei", f"{record_pointer}/id"):
        try:
            span = _span(document, root, pointer)
        except (KeyError, ValueError, IndexError):
            continue
        emitted.append(
            {
                "scheme": "LEI",
                "value": lei,
                "label": f"LEI {lei}",
                "registry_authority": "GLEIF",
                "predicate": "REGISTERED_AS",
                "pointer": pointer,
                "span": span,
            }
        )
        break
    registered_as = entity.get("registeredAs")
    if isinstance(registered_as, str) and registered_as.strip():
        registered_at = entity.get("registeredAt")
        authority = None
        if isinstance(registered_at, Mapping):
            authority = registered_at.get("id") or registered_at.get("other")
        emitted.append(
            {
                "scheme": "REGISTRATION_NUMBER",
                "value": registered_as.strip(),
                "label": f"{registered_as.strip()} ({authority})" if authority else registered_as.strip(),
                # GLEIF names the issuing register by its RA code; recording the number without
                # the register that issued it would make it unresolvable.
                "registry_authority": authority,
                "predicate": "REGISTERED_AS",
                "pointer": f"{record_pointer}/attributes/entity/registeredAs",
                "span": _span(document, root, f"{record_pointer}/attributes/entity/registeredAs"),
            }
        )
    return emitted


def _successor(
    entity: Mapping[str, object], root: Mapping[str, object], document: bytes, *, lei: str, record_pointer: str
) -> dict[str, object] | None:
    """A succession fact, but only where GLEIF actually names a successor.

    `successorEntity: {"lei": null, "name": null}` is the register saying *nothing is known*.
    Emitting an edge for it would manufacture a relationship out of an absence.
    """

    successor = entity.get("successorEntity")
    if not isinstance(successor, Mapping):
        return None
    successor_lei = successor.get("lei")
    if not isinstance(successor_lei, str) or len(successor_lei) != 20:
        return None
    pointer = f"{record_pointer}/attributes/entity/successorEntity/lei"
    return {
        "subject_lei": lei,
        "parent_resource_url": f"https://api.gleif.org/api/v1/lei-records/{successor_lei}",
        "predicate": "SUCCEEDED_BY",
        "pointer": pointer,
        "span": _span(document, root, pointer),
        "percentage_unknown_reason": (
            "A succession records replacement, not an ownership share."
        ),
    }


def _properties(
    entity: Mapping[str, object], root: Mapping[str, object], document: bytes, *, jurisdiction: object,
    record_pointer: str
) -> tuple[dict[str, object], dict[str, dict[str, int]]]:
    """The Properties panel's values, each with the span that supports it (FR-114)."""

    def nested(path: tuple[str, ...]) -> tuple[object, str | None]:
        value: object = entity
        for token in path:
            if not isinstance(value, Mapping):
                return None, None
            value = value.get(token)
        pointer = f"{record_pointer}/attributes/entity/" + "/".join(path)
        return value, pointer

    fields: dict[str, tuple[str, ...]] = {
        "legal_form": ("legalForm", "id"),
        "entity_category": ("category",),
        "entity_status": ("status",),
        "creation_date": ("creationDate",),
        "expiration_date": ("expiration", "date"),
    }
    properties: dict[str, object] = {"jurisdiction": jurisdiction}
    spans: dict[str, dict[str, int]] = {}
    if isinstance(jurisdiction, str) and jurisdiction.strip():
        for candidate in (
            f"{record_pointer}/attributes/entity/legalJurisdiction",
            f"{record_pointer}/attributes/entity/legalAddress/country",
            f"{record_pointer}/attributes/entity/headquartersAddress/country",
        ):
            try:
                if _pointer_value(root, candidate) == jurisdiction:
                    spans["jurisdiction"] = _span(document, root, candidate)
                    break
            except (KeyError, ValueError, IndexError):
                continue
    for name, path in fields.items():
        value, pointer = nested(path)
        properties[name] = value if isinstance(value, str) and value.strip() else None
        if properties[name] is not None and pointer is not None:
            try:
                spans[name] = _span(document, root, pointer)
            except (KeyError, ValueError, IndexError):
                # A value we cannot point at is a value we must not display.
                properties[name] = None
    return properties, spans


def extract_structured_gleif(document: bytes, *, record_pointer: str = "/data") -> dict[str, object]:
    """Turn one retained GLEIF JSON document into evidence-addressable records.

    `record_pointer` selects the record inside the retained document. It is `/data` for a
    single-record response and `/data/{n}` for a record on a children page, so a child keeps
    its evidence in the verbatim bytes it actually arrived in.
    """

    try:
        parsed = json.loads(document)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("GLEIF document is not valid UTF-8 JSON") from error
    root = _object(parsed, label="root")
    data = _object(_pointer_value(root, record_pointer), label="data")
    lei = data.get("id")
    if not isinstance(lei, str) or len(lei) != 20:
        raise ValueError("GLEIF record has no valid LEI")
    attributes = _object(data["attributes"], label="attributes")
    entity = _object(attributes["entity"], label="entity")
    jurisdiction = entity.get("legalJurisdiction")
    if not isinstance(jurisdiction, str) or not jurisdiction.strip():
        legal_address = entity.get("legalAddress")
        jurisdiction = legal_address.get("country") if isinstance(legal_address, Mapping) else None
    if not isinstance(jurisdiction, str) or not jurisdiction.strip():
        headquarters = entity.get("headquartersAddress")
        jurisdiction = headquarters.get("country") if isinstance(headquarters, Mapping) else None
    legal_name = _object(entity["legalName"], label="legalName")
    legal_name_text = legal_name.get("name")
    if not isinstance(legal_name_text, str) or not legal_name_text.strip():
        raise ValueError("GLEIF record has no legal name")
    aliases: list[dict[str, object]] = [
        {
            "text": legal_name_text,
            "alias_type": "legal_name",
            "script": _script_of(legal_name_text),
            "language": legal_name.get("language"),
            "pointer": f"{record_pointer}/attributes/entity/legalName/name",
            "span": _span(document, root, f"{record_pointer}/attributes/entity/legalName/name"),
        }
    ]
    seen: set[tuple[str, str]] = {(legal_name_text, "legal_name")}
    for field, fallback in (("otherNames", "trade_name"), ("transliteratedOtherNames", "transliteration")):
        candidates = entity.get(field, [])
        if not isinstance(candidates, list):
            continue
        for index, other in enumerate(candidates):
            if not isinstance(other, Mapping):
                continue
            text = other.get("name")
            if not isinstance(text, str) or not text.strip():
                continue
            declared = other.get("type")
            alias_type = _OTHER_NAME_TYPES.get(declared, fallback) if isinstance(declared, str) else fallback
            if (text, alias_type) in seen:
                continue
            seen.add((text, alias_type))
            pointer = f"{record_pointer}/attributes/entity/{field}/{index}/name"
            aliases.append(
                {
                    "text": text,
                    "alias_type": alias_type,
                    "script": _script_of(text),
                    "language": other.get("language"),
                    "pointer": pointer,
                    "span": _span(document, root, pointer),
                }
            )
    relationships = tuple(
        relationship
        for relationship in (
            _parent_relationship(root, document, relationship_name="direct-parent", predicate="DIRECT_PARENT_OF", lei=lei, record_pointer=record_pointer),
            _parent_relationship(root, document, relationship_name="ultimate-parent", predicate="ULTIMATE_PARENT_OF", lei=lei, record_pointer=record_pointer),
            _successor(entity, root, document, lei=lei, record_pointer=record_pointer),
        )
        if relationship is not None
    )
    properties, property_spans = _properties(entity, root, document, jurisdiction=jurisdiction, record_pointer=record_pointer)
    return {
        "extraction_method": "gleif-json-pointer-v1",
        "entities": [{"lei": lei, "jurisdiction": jurisdiction, "status": entity.get("entityStatus")}],
        "aliases": aliases,
        "addresses": _addresses(entity, root, document, record_pointer=record_pointer),
        "identifiers": _identifiers(lei, entity, root, document, record_pointer=record_pointer),
        "properties": properties,
        "property_spans": property_spans,
        "relationships": list(relationships),
    }
