"""GLEIF register records for the `commit_gleif_seed` door, shared by every caller.

The CLI seed command, the workbench API (which fetches) and the sandboxed Committer (which
commits without network access) build records with the same code. Fetching is injected: the
Committer replays exactly the documents the API retrieved, and re-derives every record itself.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from .gleif import extract_structured_gleif

GLEIF_ORIGIN = "https://api.gleif.org"
GLEIF_SOURCE_ID = uuid5(NAMESPACE_URL, "nodetrust:source:gleif")
MAX_RESPONSE_BYTES = 1_048_576

# (cache name, URL) -> response bytes.
Fetch = Callable[[str, str], bytes]


def valid_lei(value: str) -> str:
    lei = value.strip().upper()
    if len(lei) != 20 or not lei.isalnum():
        raise ValueError("Invalid LEI")
    return lei


def record_url(lei: str) -> str:
    return f"{GLEIF_ORIGIN}/api/v1/lei-records/{valid_lei(lei)}"


def require_gleif_url(url: str) -> str:
    """Only the public GLEIF API may supply register documents."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "api.gleif.org" or parts.query or parts.fragment:
        raise ValueError("Register documents must come from https://api.gleif.org")
    return url


def _identifier(lei: str, suffix: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nodetrust:gleif:{lei}:{suffix}"))


def _parent_lei(lei: str, relationship: Mapping[str, object], fetch: Fetch) -> str:
    resource_url = relationship.get("parent_resource_url")
    if not isinstance(resource_url, str):
        raise ValueError("GLEIF relationship has no parent resource URL")
    kind = str(relationship["predicate"]).replace("_", "-")
    document = fetch(f"{lei}.{kind}.json", require_gleif_url(resource_url))
    try:
        parent_lei = json.loads(document)["data"]["id"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("GLEIF parent resource has no LEI") from error
    if not isinstance(parent_lei, str):
        raise ValueError("GLEIF parent resource has an invalid LEI")
    return valid_lei(parent_lei)


def gleif_entity_id(lei: str) -> str:
    """The database identity commit_gleif_seed gives the entity with this LEI."""
    return _identifier(valid_lei(lei), "entity")


def gleif_seed_record(lei: str, fetch: Fetch) -> dict[str, object]:
    """One LEI record with its names and parent relationships, ready for commit_gleif_seed."""
    lei = valid_lei(lei)
    document = fetch(f"{lei}.json", record_url(lei))
    extracted = extract_structured_gleif(document)
    fetched_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    digest = hashlib.sha256(document).hexdigest()
    aliases: list[dict[str, object]] = []
    for item in cast(Sequence[Mapping[str, object]], extracted["aliases"]):
        alias = dict(item)
        pointer = str(alias["pointer"])
        span = cast(Mapping[str, object], alias["span"])
        alias.update(
            {
                "alias_id": _identifier(lei, f"alias:{pointer}"),
                "evidence_id": _identifier(lei, f"evidence:{pointer}"),
                "quoted_text": document[int(cast(int, span["start"])) : int(cast(int, span["end"]))].decode(
                    "utf-8"
                ),
            }
        )
        aliases.append(alias)
    relationships: list[dict[str, object]] = []
    for item in cast(Sequence[Mapping[str, object]], extracted["relationships"]):
        relationship = dict(item)
        pointer = str(relationship["pointer"])
        span = cast(Mapping[str, object], relationship["span"])
        object_lei = _parent_lei(lei, relationship, fetch)
        relationship.pop("parent_resource_url", None)
        relationship.pop("subject_lei", None)
        relationship.update(
            {
                "object_id": _identifier(object_lei, "entity"),
                "fact_id": _identifier(lei, f"fact:{relationship['predicate']}:{object_lei}"),
                "evidence_id": _identifier(lei, f"evidence:{pointer}"),
                "quoted_text": document[int(cast(int, span["start"])) : int(cast(int, span["end"]))].decode(
                    "utf-8"
                ),
            }
        )
        relationships.append(relationship)
    return {
        "source_id": str(GLEIF_SOURCE_ID),
        "document_id": _identifier(lei, "document"),
        "document_version_id": _identifier(lei, f"document-version:{digest}"),
        "entity_id": _identifier(lei, "entity"),
        "lei": lei,
        "jurisdiction": cast(Sequence[Mapping[str, object]], extracted["entities"])[0].get(
            "jurisdiction"
        ),
        "content": document.decode("utf-8"),
        "content_digest": digest,
        "fetched_at": fetched_at,
        "aliases": aliases,
        "relationships": relationships,
    }


def gleif_seed_records(
    leis: Iterable[str], fetch: Fetch
) -> tuple[list[dict[str, object]], list[dict[str, str]]]:
    """Build every record it can; a failure is reported per LEI rather than aborting the batch."""
    records: list[dict[str, object]] = []
    outcomes: list[dict[str, str]] = []
    for lei in leis:
        try:
            records.append(gleif_seed_record(lei, fetch))
            outcomes.append({"lei": lei, "outcome": "prepared"})
        except (OSError, ValueError, KeyError) as error:
            outcomes.append({"lei": lei, "outcome": "failed", "reason": type(error).__name__})
    return records, outcomes


def http_fetch(recorded: dict[str, tuple[str, bytes]] | None = None) -> Fetch:
    """Fetch from the public GLEIF API, optionally recording each response for replay."""

    def fetch(cache_name: str, url: str) -> bytes:
        import httpx

        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            response = client.get(
                require_gleif_url(url),
                headers={"Accept": "application/vnd.api+json", "User-Agent": "NodeTrust-MVP/1.0"},
            )
        response.raise_for_status()
        payload = response.content
        if len(payload) > MAX_RESPONSE_BYTES:
            raise ValueError("GLEIF response exceeds the 1 MiB source bound")
        if recorded is not None:
            recorded[cache_name] = (url, payload)
        return payload

    return fetch


def replay_fetch(documents: Mapping[str, tuple[str, bytes]]) -> Fetch:
    """Serve only documents that were recorded for exactly this name and URL."""

    def fetch(cache_name: str, url: str) -> bytes:
        entry = documents.get(cache_name)
        if entry is None or entry[0] != url:
            raise OSError("Register document was not supplied with the command")
        return entry[1]

    return fetch


# Mirrors nodetrust_resolution.mentions.name_key for ranking only; identity decisions never use
# this module. "BANCO BILBAO VIZCAYA ARGENTARIA SOCIEDAD ANONIMA" ranks as "Banco Bilbao ...".
_LEGAL_FORM = re.compile(
    r"(?:[\s,]+(?:s\s?a\s?u?|s\s?l\s?u?|s\s?a\s?b|s\s?a(?:\s?b)?\s+de\s+c\s?v|s\s+de\s+r\s?l(?:\s+de\s+c\s?v)?|"
    r"s\s?coop(?:\s?[a-z])?|sociedad cooperativa|cooperativa|coop|inc|incorporated|ltd|limited|plc|llc|"
    r"ag|se|n\s?v|b\s?v|gmbh|corp|corporation|co|company|sociedad anonima|sociedad limitada))+$"
)


def _rank_key(name: str) -> str:
    text = unicodedata.normalize("NFKD", name)
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    text = " ".join(re.sub(r"[^\w\s&]", " ", text).split())
    previous = None
    while previous != text:
        previous, text = text, _LEGAL_FORM.sub("", text).strip()
    return text


def rank_register_matches(
    name: str, rows: Iterable[Mapping[str, str | None]]
) -> list[Mapping[str, str | None]]:
    """The entity named exactly first ("Irizar" -> IRIZAR S. COOP, not IRIZAR U.K. LIMITED),
    then names that extend it; active registrations before lapsed ones, branches last."""
    wanted = _rank_key(name)

    def rank(row: Mapping[str, str | None]) -> tuple[int, int, int, int, int]:
        key = _rank_key(row["name"] or "")
        return (
            0 if key == wanted else 1 if key.startswith(wanted) else 2,
            0 if row["registration_status"] == "ISSUED" else 1,
            0 if row["entity_status"] == "ACTIVE" else 1,
            1 if "branch" in (row["name"] or "").casefold() else 0,
            len(key),
        )

    return sorted(rows, key=rank)


def _row(item: Mapping[str, Any]) -> dict[str, str | None]:
    attributes = item.get("attributes", {})
    entity = attributes.get("entity", {})
    return {
        "lei": str(item.get("id")),
        "name": (entity.get("legalName") or {}).get("name"),
        "jurisdiction": entity.get("jurisdiction"),
        "entity_status": entity.get("status"),
        "registration_status": (attributes.get("registration") or {}).get("status"),
    }


def search_gleif(name: str, limit: int = 8) -> list[dict[str, str | None]]:
    """Discovery only: candidates for an analyst to choose from, never an identity decision.

    GLEIF's own ordering favours subsidiaries that repeat a group's name, so the exact entity
    ("Telefonica" -> TELEFONICA SA) is ranked first here, active registrations before lapsed ones.
    """
    import httpx

    text = name.strip()
    if not 2 <= len(text) <= 200:
        raise ValueError("Enter a company name")
    headers = {"Accept": "application/vnd.api+json"}
    with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
        fulltext = client.get(
            f"{GLEIF_ORIGIN}/api/v1/lei-records",
            params={"filter[fulltext]": text, "page[size]": 50},
            headers=headers,
        )
        fulltext.raise_for_status()
        rows = {row["lei"]: row for row in map(_row, fulltext.json().get("data", []))}
        completions = client.get(
            f"{GLEIF_ORIGIN}/api/v1/autocompletions",
            params={"field": "fulltext", "q": text},
            headers=headers,
        )
        extra = [
            str(ref["id"])
            for item in (completions.json().get("data", []) if completions.is_success else [])
            if isinstance(ref := ((item.get("relationships") or {}).get("lei-records") or {}).get("data"), dict)
            and ref.get("id") and str(ref["id"]) not in rows
        ][:10]
        if extra:
            records = client.get(
                f"{GLEIF_ORIGIN}/api/v1/lei-records",
                params={"filter[lei]": ",".join(extra), "page[size]": len(extra)},
                headers=headers,
            )
            if records.is_success:
                rows.update({row["lei"]: row for row in map(_row, records.json().get("data", []))})
    ranked = rank_register_matches(text, rows.values())
    return [dict(row) for row in ranked[: max(1, min(20, limit))]]


def direct_children(lei: str, limit: int = 50) -> list[str]:
    import httpx

    url = f"{record_url(lei)}/direct-children?page%5Bsize%5D={max(1, min(200, limit))}"
    with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
        response = client.get(url, headers={"Accept": "application/vnd.api+json"})
    response.raise_for_status()
    return [valid_lei(str(item["id"])) for item in response.json().get("data", [])][:limit]
