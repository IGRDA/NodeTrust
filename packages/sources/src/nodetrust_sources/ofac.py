"""Deterministic OFAC SDN extraction (FR-106, ADR-0061).

The advanced SDN export publishes, in structured form, what OFAC itself asserts: who is
listed, under which programme, and — in `ProfileRelationships` — how listed parties relate to
one another. Committing those published relations gives a genuine sanctioned subgraph without
inventing a single link, which is the whole point of BEH-043's join rule.

One relation type is deliberately not committed. OFAC publishes `Associate Of`, which is
exactly the vague association INV-011 bans and DOM-002 rules on: evidence that supports only a
vague association produces a `ReviewCase`, not an edge. Excluded relations are returned in
`excluded_relationships` with their reason, so dropping a source's data stays visible as a
decision rather than looking like a bug.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from typing import Final

from nodetrust_domain import is_valid_lei as is_valid_lei

EXTRACTION_METHOD: Final = "ofac-sdn-advanced-v1"
_NS: Final = re.compile(r"^\{[^}]*\}")

# OFAC RelationTypeID -> registered CTR-003 predicate.
_RELATION_PREDICATES: Final[dict[str, str]] = {
    "15003": "OWNED_OR_CONTROLLED_BY",
    "92019": "OWNS_CONTROLS_OR_OPERATES",
    "15002": "ACTING_FOR",
    "15001": "PROVIDING_SUPPORT_TO",
    "91725": "LEADER_OR_OFFICIAL_OF",
    "91900": "PRINCIPAL_EXECUTIVE_OFFICER_OF",
    "15004": "FAMILY_MEMBER_OF",
    "91422": "SIGNIFICANT_ROLE_IN",
    "92122": "PROPERTY_IN_THE_INTEREST_OF",
}
_EXCLUDED_RELATIONS: Final[dict[str, str]] = {
    "1555": (
        "OFAC's 'Associate Of' is a vague association. INV-011 bans it as a predicate and "
        "DOM-002 rules that such evidence produces a ReviewCase, not an edge."
    ),
}

# OFAC AliasTypeID -> CTR-002 alias type.
_ALIAS_TYPES: Final[dict[str, str]] = {
    "1403": "legal_name",
    "1400": "trade_name",
    "1402": "trade_name",
    "1401": "former_name",
}

_PARTY_KINDS: Final[dict[str, str]] = {"1": "Person", "2": "Company", "5": "Company"}


def _tag(element: ElementTree.Element) -> str:
    return _NS.sub("", element.tag)


def _find_all(root: ElementTree.Element, name: str) -> list[ElementTree.Element]:
    return [element for element in root.iter() if _tag(element) == name]


def _span(document: bytes, tag: str, value: str) -> dict[str, int]:
    encoded = value.encode("utf-8")
    for match in re.finditer(re.escape(f"<{tag}".encode()), document):
        close = document.find(b">", match.start())
        if close < 0:
            continue
        if document[close + 1: close + 1 + len(encoded)] == encoded:
            return {"start": close + 1, "end": close + 1 + len(encoded)}
    start = document.find(encoded)
    if start < 0:
        raise ValueError(f"OFAC value {value!r} has no exact retained byte span")
    return {"start": start, "end": start + len(encoded)}


def _date(element: ElementTree.Element) -> str | None:
    parts = {}
    for child in element.iter():
        name = _tag(child)
        if name in {"Year", "Month", "Day"} and child.text:
            parts[name] = child.text.strip()
    if not {"Year", "Month", "Day"} <= set(parts):
        return None
    return f"{int(parts['Year']):04d}-{int(parts['Month']):02d}-{int(parts['Day']):02d}"


def extract_sdn(document: bytes) -> dict[str, object]:
    """Turn a retained SDN advanced export into parties, designations and published relations."""

    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as error:
        raise ValueError("OFAC SDN export is not well-formed XML") from error

    sub_types = {
        element.get("ID", ""): element.get("PartyTypeID", "")
        for element in _find_all(root, "PartySubType")
    }
    lists = {
        element.get("ID", ""): (element.text or "").strip() for element in _find_all(root, "List")
    }
    relation_labels = {
        element.get("ID", ""): (element.text or "").strip()
        for element in _find_all(root, "RelationType")
    }

    # Identifiers live in a separate top-level section keyed by IdentityID, not inside the party.
    identity_documents: dict[str, list[dict[str, object]]] = {}
    for registration in _find_all(root, "IDRegDocument"):
        identity_id = registration.get("IdentityID", "")
        number = next(
            (child.text or "").strip()
            for child in registration
            if _tag(child) == "IDRegistrationNo"
        ) if any(_tag(child) == "IDRegistrationNo" for child in registration) else ""
        if not number:
            continue
        scheme = "LEI" if is_valid_lei(number) else "REGISTRATION_NUMBER"
        identity_documents.setdefault(identity_id, []).append({"scheme": scheme, "value": number})

    parties: list[dict[str, object]] = []
    for party in _find_all(root, "DistinctParty"):
        profile = next((child for child in party if _tag(child) == "Profile"), None)
        if profile is None:
            continue
        profile_id = profile.get("ID", "")
        entity_type = _PARTY_KINDS.get(sub_types.get(profile.get("PartySubTypeID", ""), ""), "Company")

        aliases: list[dict[str, object]] = []
        identifiers: list[dict[str, object]] = []
        seen: set[tuple[str, str]] = set()
        for identity in _find_all(profile, "Identity"):
            identifiers.extend(identity_documents.get(identity.get("ID", ""), []))
            for alias in _find_all(identity, "Alias"):
                alias_type = _ALIAS_TYPES.get(alias.get("AliasTypeID", ""), "trade_name")
                for value in _find_all(alias, "NamePartValue"):
                    text = (value.text or "").strip()
                    if not text or (text, alias_type) in seen:
                        continue
                    seen.add((text, alias_type))
                    aliases.append(
                        {
                            "text": text,
                            "alias_type": alias_type,
                            "script": "Latn",
                            "language": None,
                            "span": _span(document, "NamePartValue", text),
                        }
                    )
        if not aliases:
            continue
        if not any(alias["alias_type"] == "legal_name" for alias in aliases):
            aliases[0] = {**aliases[0], "alias_type": "legal_name"}
        parties.append(
            {
                "profile_id": profile_id,
                "entity_type": entity_type,
                "aliases": aliases,
                "identifiers": identifiers,
                "lei": next(
                    (str(i["value"]) for i in identifiers if i["scheme"] == "LEI"), None
                ),
            }
        )

    def element_span(tag: str, attribute: str, value: str) -> dict[str, int] | None:
        """Byte range of the element declaring this record, so a fact cites its own source."""

        pattern = re.compile(
            rf'<{re.escape(tag)}\b[^>]*{re.escape(attribute)}="{re.escape(value)}"[^>]*>?'.encode()
        )
        match = pattern.search(document)
        if match is None:
            return None
        return {"start": match.start(), "end": match.end()}

    designations: list[dict[str, object]] = []
    for entry in _find_all(root, "SanctionsEntry"):
        programmes = [
            (child.text or "").strip()
            for measure in _find_all(entry, "SanctionsMeasure")
            for child in measure
            if _tag(child) == "Comment" and (child.text or "").strip()
        ]
        listed_on = next(
            (_date(event) for event in _find_all(entry, "EntryEvent") if _date(event)), None
        )
        designations.append(
            {
                "profile_id": entry.get("ProfileID", ""),
                "predicate": "DESIGNATED_BY",
                "authority": "OFAC",
                "authority_label": "US Department of the Treasury, Office of Foreign Assets Control",
                "list_name": lists.get(entry.get("ListID", ""), "SDN List"),
                "programme": programmes[0] if programmes else None,
                "listed_on": listed_on,
                "entry_id": entry.get("ID", ""),
                "span": element_span("SanctionsEntry", "ID", entry.get("ID", "")),
            }
        )

    relationships: list[dict[str, object]] = []
    excluded: list[dict[str, object]] = []
    for relation in _find_all(root, "ProfileRelationship"):
        type_id = relation.get("RelationTypeID", "")
        label = relation_labels.get(type_id, "")
        record: dict[str, object] = {
            "from_profile_id": relation.get("From-ProfileID", ""),
            "to_profile_id": relation.get("To-ProfileID", ""),
            "relation_label": label,
            "former": relation.get("Former", "false") == "true",
            "relation_type_id": type_id,
            "span": element_span("ProfileRelationship", "ID", relation.get("ID", "")),
        }
        if type_id in _EXCLUDED_RELATIONS:
            excluded.append({**record, "reason": _EXCLUDED_RELATIONS[type_id]})
            continue
        predicate = _RELATION_PREDICATES.get(type_id)
        if predicate is None:
            excluded.append({
                **record,
                "reason": f"OFAC relation type {type_id!r} maps to no registered CTR-003 predicate.",
            })
            continue
        relationships.append({**record, "predicate": predicate})

    return {
        "extraction_method": EXTRACTION_METHOD,
        "parties": parties,
        "designations": designations,
        "relationships": relationships,
        "excluded_relationships": excluded,
    }
