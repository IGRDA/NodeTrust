"""Abstain-by-default director extraction from DEF 14A proxy tables (FR-105).

Proxy statements are HTML written by hundreds of different filing agents, so there is no
table shape this can rely on. The design consequence is deliberate: **this extractor's
default answer is nothing.** A row is accepted only when a recognisable director table
yields an unambiguous (person, role, issuer) triple whose name looks like a person's name.

That means this pass contributes little, and often zero, for any given filer. That is the
accepted outcome. The alternative — relaxing the checks until rows come out — would put
guessed people into a graph whose entire claim is that it does not guess.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from typing import Final

EXTRACTION_METHOD: Final = "edgar-def14a-table-v1"

# A director table must be introduced by a heading that says so. Without it we cannot tell a
# board table from a compensation table, an audit-fee table, or a beneficial-ownership table.
_SECTION: Final = re.compile(
    r"(election\s+of\s+directors|board\s+of\s+directors|director\s+nominees|continuing\s+directors)",
    re.IGNORECASE,
)
_TABLE: Final = re.compile(r"<table\b.*?</table>", re.IGNORECASE | re.DOTALL)
_ROW: Final = re.compile(r"<tr\b.*?</tr>", re.IGNORECASE | re.DOTALL)
_CELL: Final = re.compile(r"<t([hd])\b[^>]*>(.*?)</t\1>", re.IGNORECASE | re.DOTALL)
_TAGS: Final = re.compile(r"<[^>]+>")

_NAME_HEADER: Final = re.compile(r"\bname\b", re.IGNORECASE)
_ROLE_HEADER: Final = re.compile(r"\b(position|title|role|principal\s+occupation)\b", re.IGNORECASE)
# "Director Since" is a specific, standard SEC nominee-table column with no other legitimate
# reading: a table carrying it is a board-of-directors nominee table by construction, so a
# listed person's row does not also need their (often unrelated) day-job occupation text to
# separately repeat the word "director". This is a second, narrower acceptance path, not a
# loosening of the existing one: it adds a stronger structural signal, it never substitutes
# for the name check, and a table without this column still needs the original role match.
_DIRECTOR_SINCE_HEADER: Final = re.compile(r"director\s+since", re.IGNORECASE)

# A person's name: at least two capitalised words, no digits, not a running total or a footer.
_PERSON_NAME: Final = re.compile(r"^[A-Z][A-Za-z'`\-\.]+(?:\s+[A-Z][A-Za-z'`\-\.]+){1,4}$")
_NOT_A_NAME: Final = re.compile(
    r"^(total|subtotal|continued|see\s|page\b|name\b|director\b|all\s)", re.IGNORECASE
)
_DIRECTOR_ROLE: Final = re.compile(r"\b(director|chair|chairman|chairwoman|board)\b", re.IGNORECASE)


def _clean(fragment: str) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", fragment)).split())


def _looks_like_a_person(value: str) -> bool:
    if not value or any(character.isdigit() for character in value):
        return False
    if _NOT_A_NAME.match(value):
        return False
    return bool(_PERSON_NAME.match(value))


def extract_proxy_directors(
    document: bytes, *, issuer: Mapping[str, object]
) -> dict[str, object]:
    """Extract director roles from a retained DEF 14A, or nothing at all."""

    issuer_cik = issuer.get("cik")
    issuer_name = issuer.get("name")
    if not isinstance(issuer_cik, str) or not isinstance(issuer_name, str):
        raise ValueError("a proxy role needs the issuer it attaches to")

    try:
        text = document.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return _empty()
    if not _SECTION.search(text):
        return _empty()

    people: list[dict[str, object]] = []
    relationships: list[dict[str, object]] = []
    seen: set[str] = set()

    for table in _TABLE.finditer(text):
        rows = _ROW.findall(table.group(0))
        if len(rows) < 2:
            continue
        header = [_clean(cell) for _, cell in _CELL.findall(rows[0])]
        name_column = next((i for i, cell in enumerate(header) if _NAME_HEADER.search(cell)), None)
        if name_column is None:
            continue
        role_column = next((i for i, cell in enumerate(header) if _ROLE_HEADER.search(cell)), None)
        is_nominee_table = any(_DIRECTOR_SINCE_HEADER.search(cell) for cell in header)

        for row in rows[1:]:
            cells = [_clean(cell) for _, cell in _CELL.findall(row)]
            if name_column >= len(cells):
                continue
            name = cells[name_column]
            if not _looks_like_a_person(name) or name in seen:
                continue
            free_text_role = (
                cells[role_column] if role_column is not None and role_column < len(cells) else ""
            )
            if is_nominee_table:
                # The table's own header already establishes every listed row as a director
                # nominee; a free-text occupation column, if present, is carried as context.
                role = "Director" if not free_text_role else free_text_role
            else:
                role = free_text_role
                # Without a role column we cannot distinguish a director from any other listed
                # person, so the row is dropped rather than assumed.
                if not role or not _DIRECTOR_ROLE.search(role):
                    continue
            # The span cites the whole retained row, not just the name cell. A name alone
            # states who; it does not state that they are a director of this issuer — only the
            # row, naming both the person and (via the table's own header context) the role,
            # entails the claim. A live judge confirmed this exact gap: the same claim over a
            # name-only span was refused as `not_entailed`; over the row's full span it was
            # correctly `entailed` (`experiments/results/006-live-agent-canary.md`).
            row_bytes = row.encode("utf-8")
            start = document.find(row_bytes)
            if start < 0 or name.encode("utf-8") not in row_bytes:
                # The row does not appear verbatim in the retained bytes, or the cleaned name
                # was not actually drawn from this row's own bytes, so there is no span, so it
                # is not evidence.
                continue
            seen.add(name)
            people.append(
                {"name": name, "identifier": None, "identity_state": "candidate", "source": "def14a"}
            )
            relationships.append(
                {
                    "predicate": "DIRECTOR_OF",
                    "person_name": name,
                    "person_cik": None,
                    "issuer_cik": issuer_cik,
                    "issuer_name": issuer_name,
                    "role_title": role,
                    "valid_from": None,
                    "span": {"start": start, "end": start + len(row_bytes)},
                }
            )

    return {
        "extraction_method": EXTRACTION_METHOD,
        "people": people,
        "relationships": relationships,
    }


def _empty() -> dict[str, object]:
    return {"extraction_method": EXTRACTION_METHOD, "people": [], "relationships": []}
