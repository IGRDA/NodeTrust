"""Bind evidenced source mentions to candidates without cross-document identity merges."""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any
from uuid import UUID, uuid5

_NAMESPACE = UUID("db5a9de8-6fd8-46c4-bcbb-4a788ff199fe")
# Only predicates with unambiguous endpoint types can create source-scoped candidates.
MENTION_ENDPOINT_TYPES = {
    **dict.fromkeys(
        (
            "OFFICER_OF",
            "DIRECTOR_OF",
            "HOLDS_ROLE_AT",
            "LEADER_OR_OFFICIAL_OF",
            "PRINCIPAL_EXECUTIVE_OFFICER_OF",
        ),
        ("Person", "Company"),
    ),
    **dict.fromkeys(
        ("ACQUIRED", "INVESTED_IN", "SOLD_ASSET_TO", "FINANCED", "LENT_TO", "PAID", "SUPPLIES"),
        ("Company", "Company"),
    ),
    "REGISTERED_AT": ("Company", "Address"),
    "HEADQUARTERED_AT": ("Company", "Address"),
    "REGISTERED_AS": ("Company", "RegistrationId"),
}


# A mention becomes a candidate entity only when the source names it. Descriptions ("his wife",
# "the company", "its CEO") are references to someone, not names, and would otherwise become
# people called "His wife" in the database.
_PRONOUNS = frozenset(
    {
        "he", "she", "it", "they", "him", "her", "his", "hers", "its", "their", "theirs",
        "our", "my", "your", "who", "whom", "whose",
    }
)
_REFERRING_WORDS = _PRONOUNS | frozenset(
    {
        "the", "a", "an", "this", "that", "these", "those", "el", "la", "los", "las",
        "un", "una", "wife", "husband", "son",
        "daughter", "father", "mother", "brother", "sister", "spouse", "partner", "chairman",
        "chairwoman", "chair", "president", "ceo", "founder", "owner", "company", "group",
        "firm", "bank", "subsidiary", "parent", "board", "executive", "director",
        "grupo", "sociedad", "empresa", "compañía", "compania",
        "corporation", "business", "retailer", "spanish", "british", "american",
        "european", "french", "german", "italian", "mexican", "indian", "chinese",
        "japanese",
    }
)


def _is_proper_name(name: str) -> bool:
    words = re.findall(r"[^\W\d_]+", name)
    # "His wife", "its CEO": a pronoun at the start refers to someone named elsewhere.
    if not words or words[0].casefold() in _PRONOUNS:
        return False
    # "the company", "this bank": nothing in the phrase is a name ("The PNC Group" is).
    if all(word.casefold() in _REFERRING_WORDS for word in words):
        return False
    # In scripts with letter case, a name has at least one capitalised word; caseless scripts
    # (e.g. Chinese, Arabic) carry no such signal and are not judged by it.
    cased = [word for word in words if word.lower() != word.upper()]
    return not cased or any(word[0].isupper() for word in cased)


# Legal-form suffixes that do not distinguish one company from another in running text:
# "Mercadona" names MERCADONA SA, "Telefónica" names TELEFONICA, S.A.
# Kept identical to nodetrust_sources.gleif_seed._LEGAL_FORM (a test holds them together).
# Cooperatives ("Irizar S. Coop.") and Mexican forms ("S.A. de C.V.") are legal forms too.
_LEGAL_FORM = re.compile(
    r"(?:[\s,]+(?:s\s?a\s?u?|s\s?l\s?u?|s\s?a\s?b|s\s?a(?:\s?b)?\s+de\s+c\s?v|s\s+de\s+r\s?l(?:\s+de\s+c\s?v)?|"
    r"s\s?coop(?:\s?[a-z])?|sociedad cooperativa|cooperativa|coop|inc|incorporated|ltd|limited|plc|llc|"
    r"ag|se|n\s?v|b\s?v|gmbh|corp|corporation|co|company|sociedad anonima|sociedad limitada))+$"
)


def name_key(name: str) -> str:
    """Case-, accent-, punctuation- and legal-form-insensitive form of a company name."""
    text = unicodedata.normalize("NFKD", name)
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    text = re.sub(r"[^\w\s&]", " ", text)
    text = " ".join(text.split())
    previous = None
    while previous != text:
        previous, text = text, _LEGAL_FORM.sub("", text).strip()
    return text


_INITIALISM_SKIP = frozenset({"de", "del", "la", "las", "los", "el", "y", "e", "of", "the", "and", "&"})


def _initialism(key: str) -> str | None:
    """"banco bilbao vizcaya argentaria" -> "bbva"; None when too short to be distinctive."""
    letters = "".join(word[0] for word in key.split() if word not in _INITIALISM_SKIP)
    return letters if len(letters) >= 3 else None


def _written_as_initialism(text: str) -> bool:
    letters = text.replace(".", "").strip()
    return 3 <= len(letters) <= 8 and letters.isalpha() and letters.isupper()


def link_research_target(
    claim: Mapping[str, Any], target_id: str, target_names: Sequence[str]
) -> dict[str, Any]:
    """Link names of the analyst's research target to that entity; nothing else is linked.

    A mention links when its name equals one of the target's recorded names, or when it is
    written in capitals as the initialism of one ("BBVA" for Banco Bilbao Vizcaya Argentaria):
    sources rarely repeat a register's legal name. It keeps its mention text, which must still
    appear in the entailed span (see bind_source_mentions).
    """
    keys = {key for key in (name_key(name) for name in target_names) if key}
    initialisms = {short for short in map(_initialism, keys) if short}
    linked = deepcopy(dict(claim))
    for field in ("subject_ref", "object_ref"):
        ref = linked.get(field)
        if (
            isinstance(ref, Mapping)
            and ref.get("kind") == "mention"
            and ref.get("entity_id") is None
            and (
                name_key(text := str(ref.get("mention_text") or "")) in keys
                or (_written_as_initialism(text) and text.replace(".", "").casefold() in initialisms)
            )
        ):
            linked[field] = {**ref, "kind": "resolved", "entity_id": target_id}
    return linked


def _linked(ref: Mapping[str, Any]) -> bool:
    """A reference linked to the research target: resolved, and still carrying its source name."""
    return (
        ref.get("kind") == "resolved"
        and ref.get("entity_id") is not None
        and bool(str(ref.get("mention_text") or "").strip())
    )


# Lower-case words that belong inside personal names ("Juan de la Fuente", "Ursula von der Leyen").
_NAME_PARTICLES = frozenset(
    {"de", "del", "la", "las", "los", "da", "das", "do", "dos", "di", "du", "van", "von", "der",
     "den", "ter", "le", "bin", "ibn", "al", "el"}
)
_LEGAL_SUFFIX_WORDS = frozenset(
    {"sa", "sl", "slu", "sau", "inc", "ltd", "plc", "llc", "ag", "se", "nv", "bv", "gmbh", "corp"}
)


def _full_person_name(name: str) -> bool:
    """A person's full name: two or more words, all capitalised except name particles.

    A surname alone ("Herrero") names a family, and "Herrero and her husband" is a description.
    """
    words = re.findall(r"[^\W\d_]+", name)
    cased = [word for word in words if word.lower() != word.upper()]
    if not cased:
        return True  # caseless scripts carry no such signal
    return (
        len(words) >= 2
        and all(word[0].isupper() or word in _NAME_PARTICLES for word in cased)
        and not any(word.casefold() in _LEGAL_SUFFIX_WORDS for word in words)
    )


TARGET_OWNER_TYPES = {"OWNS": ("Person", "Company")}


def bind_source_mentions(
    claim: Mapping[str, Any], evidence: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Resolve references within one entailed span, leaving global identity as candidate.

    A URL, domain or shared name never merges people or companies across documents.
    Both names must occur in the same independently entailed span; missing context abstains.
    A side already linked to the research target stays linked, and its name must also occur.
    """
    refs = [claim.get(field, {}) for field in ("subject_ref", "object_ref")]
    linked = [_linked(ref) for ref in refs]
    types = MENTION_ENDPOINT_TYPES.get(str(claim.get("predicate")))
    if types is None and linked == [False, True]:
        # Named owners of the analyst's target company. Only the owner can become a candidate;
        # a company that owns another must itself be resolved (e.g. from the register).
        types = TARGET_OWNER_TYPES.get(str(claim.get("predicate")))
    if types is None:
        return None
    if all(linked) or any(
        not is_linked and (ref.get("kind") != "mention" or ref.get("entity_id") is not None)
        for ref, is_linked in zip(refs, linked, strict=True)
    ):
        return None
    names = [str(ref.get("mention_text") or "").strip() for ref in refs]
    if any(
        len(name) < 2 or name.casefold() in {"entity", "company", "person", "unknown"}
        or not _is_proper_name(name)
        for name in names
    ):
        return None
    for span in sorted(evidence, key=lambda row: str(row["evidence_id"])):
        if span.get("entailment", {}).get("verdict") != "entailed":
            continue
        text = _visible_name_text(re.sub(r"<[^>]*>", " ", str(span["quoted_text"])))
        if not all(
            re.search(r"(?<!\w)" + re.escape(_visible_name_text(name)) + r"(?!\w)", text)
            for name in names
        ):
            continue
        bound = deepcopy(dict(claim))
        entities = []
        for field, name, kind, is_linked in zip(
            ("subject_ref", "object_ref"), names, types, linked, strict=True
        ):
            if is_linked:
                continue
            if kind == "Person" and not _full_person_name(name):
                return None
            identifier = str(
                uuid5(_NAMESPACE, str(span["document_version_id"]) + "\n" + kind + "\n" + name)
            )
            bound[field] = {**bound[field], "kind": "resolved", "entity_id": identifier}
            entities.append(
                {
                    "entity_id": identifier,
                    "type": kind,
                    "identity_state": "candidate",
                    "name": name,
                    "evidence_id": str(span["evidence_id"]),
                    "document_version_id": str(span["document_version_id"]),
                    "claim_id": str(claim["claim_id"]),
                    "reference_field": field,
                    "binding_version": "source-mention-v1",
                }
            )
        return bound, entities
    return None


# Reconstructed 2026-09-25: an edit accidentally dropped the original helper, and the file was
# not yet in version control. Behaviour follows its callers and tests: names match text as a
# reader sees it, with entities decoded and typographic hyphens and spacing unified.
_HYPHENS = dict.fromkeys(
    map(ord, "‐‑‒–—―−﹘﹣－"), "-"
)


def _visible_name_text(value: str) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(value)).translate(_HYPHENS)
    return " ".join(text.split())
