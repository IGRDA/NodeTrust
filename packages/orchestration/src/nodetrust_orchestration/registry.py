"""Add official-register companies and evidenced trade names through the isolated Committer.

The API queues commands in its own command directory; only the Committer writes the database.
A GLEIF command carries the exact register responses the API retrieved, and the Committer
re-derives every record from them rather than trusting prepared rows. A trade-name command
names a quote on a page this workbench already retained from an approved source; the Committer
re-locates that quote in the retained bytes before committing the page, the span and the alias.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from nodetrust_sources.gleif_seed import (
    direct_children,
    gleif_entity_id,
    gleif_seed_records,
    http_fetch,
    replay_fetch,
    require_gleif_url,
    valid_lei,
)

from .knowledge import retained_documents, retained_quote, source_span
from .workbench import RunStore, atomic_json

_DIRECTORY = "registry"
_MAX_COMPANIES = 60


class RegistryPort(Protocol):
    def commit_gleif_seed(self, records: object) -> object: ...
    def commit_corpus_batch(self, batch: object) -> object: ...


def _command_path(commands: Path, command_id: str) -> Path:
    return commands / _DIRECTORY / f"{UUID(command_id)}.json"


def _write_command(commands: Path, command: Mapping[str, Any]) -> None:
    path = _command_path(commands, str(command["command_id"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, dict(command))


def _receipt_path(receipts: Path, command_id: str) -> Path:
    return receipts / _DIRECTORY / f"{UUID(command_id)}.json"


def queue_companies(
    commands: Path,
    leis: list[str],
    *,
    include_children: bool,
    fetch_factory: Callable[[dict[str, tuple[str, bytes]]], Callable[[str, str], bytes]] = http_fetch,
    children: Callable[[str], list[str]] = direct_children,
) -> dict[str, Any]:
    """Retrieve register records now; the Committer commits them from exactly these bytes."""
    wanted = list(dict.fromkeys(valid_lei(lei) for lei in leis))
    if not wanted:
        raise ValueError("Choose at least one company")
    if include_children:
        for lei in list(wanted):
            wanted.extend(child for child in children(lei) if child not in wanted)
    wanted = wanted[:_MAX_COMPANIES]
    recorded: dict[str, tuple[str, bytes]] = {}
    records, outcomes = gleif_seed_records(wanted, fetch_factory(recorded))
    if not records:
        raise ValueError("The official register did not return these companies")
    command_id = str(uuid4())
    _write_command(
        commands,
        {
            "command_id": command_id,
            "kind": "gleif",
            "leis": [str(record["lei"]) for record in records],
            "documents": {
                name: {"url": url, "content": base64.b64encode(payload).decode()}
                for name, (url, payload) in recorded.items()
            },
        },
    )
    return {
        "command_id": command_id,
        "outcomes": outcomes,
        # Deterministic, so the analyst can target the company as soon as the commit lands.
        "entity_refs": {str(record["lei"]): gleif_entity_id(str(record["lei"])) for record in records},
    }


def _whole_word(text: str, needle: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", text) is not None


def _retained_page(store: RunStore, run_id: str, url: str) -> dict[str, Any]:
    document = retained_documents(store, str(UUID(run_id))).get(url)
    if document is None:
        raise ValueError("That page is not retained by this research run")
    if document.get("preview_only"):
        raise ValueError("Approve this website as a source first; the page was only previewed")
    return document


def queue_trade_name(
    commands: Path,
    store: RunStore,
    *,
    run_id: str,
    url: str,
    quote: str,
    entity_id: str,
    text: str,
    require_current: Callable[[list[Mapping[str, Any]]], None],
) -> dict[str, Any]:
    """Queue an alias whose evidence is the analyst-chosen quote on a retained, approved page."""
    name = " ".join(text.split())
    if not 1 <= len(name) <= 200:
        raise ValueError("Enter the trade name")
    document = _retained_page(store, run_id, url)
    require_current([document["source"]])
    found = retained_quote(str(document.get("text", "")), quote)
    if found is None:
        raise ValueError("The quote is not on the retained page")
    if not _whole_word(found, name):
        raise ValueError(f"The quote must contain “{name}” exactly")
    command_id = str(uuid4())
    _write_command(
        commands,
        {
            "command_id": command_id,
            "kind": "trade_name",
            "run_id": str(UUID(run_id)),
            "url": url,
            "quote": found,
            "entity_id": str(UUID(entity_id)),
            "text": name,
        },
    )
    return {"command_id": command_id}


def command_status(receipts: Path, commands: Path, command_id: str) -> dict[str, Any]:
    receipt = _receipt_path(receipts, command_id)
    if receipt.exists():
        return dict(json.loads(receipt.read_text()))
    if _command_path(commands, command_id).exists():
        return {"command_id": command_id, "status": "queued"}
    raise KeyError(command_id)


def trade_name_batch(document: Mapping[str, Any], quote: str, entity_id: str, text: str) -> dict[str, Any]:
    """One page, one exact span on it, and the alias that span evidences."""
    raw = str(document.get("raw_text") or document.get("text") or "")
    span = source_span(raw, quote)
    if span is None:
        raise ValueError("The quote is not in the retained page bytes")
    start, end = span
    meta = document["document"]
    source = dict(document["source"])
    digest = str(meta["content_digest"]).removeprefix("sha256:")
    version = str(meta["document_version_id"])
    evidence_id = str(uuid5(NAMESPACE_URL, f"nodetrust:trade-name:evidence:{version}:{start}:{end}"))
    return {
        "sources": [source],
        "documents": [
            {
                "document_version_id": version,
                "document_id": str(meta["document_id"]),
                "source_id": str(source["source_id"]),
                "url": str(document["url"]),
                "fetched_at": str(meta["fetched_at"]),
                "sha256": digest,
                "blob_path": str(meta.get("blob_ref") or f"workbench/{digest}"),
                "retrieval_method": "workbench-retained-page",
                "record": {"url": str(document["url"]), "sha256": digest},
            }
        ],
        "evidence": [
            {
                "evidence_id": evidence_id,
                "document_version_id": version,
                "source_id": str(source["source_id"]),
                "start": start,
                "end": end,
                "quoted_text": raw[start:end],
                "script": "Latn",
                "language": None,
                "independence_group": str(
                    (source.get("independence") or {}).get("independence_group") or source["source_id"]
                ),
                "method": "analyst-selected-quote-v1",
            }
        ],
        "aliases": [
            {
                "alias_id": str(uuid5(NAMESPACE_URL, f"nodetrust:trade-name:{entity_id}:{text}")),
                "entity_id": entity_id,
                "text": text,
                "script": "Latn",
                "language": None,
                "alias_type": "trade_name",
                "valid_from": None,
                "valid_to": None,
                "evidence_id": evidence_id,
            }
        ],
    }


def _execute(
    command: Mapping[str, Any],
    store: RunStore,
    port: RegistryPort,
    require_current: Callable[[list[Mapping[str, Any]]], None],
) -> object:
    if command["kind"] == "gleif":
        documents = {
            str(name): (require_gleif_url(str(item["url"])), base64.b64decode(str(item["content"])))
            for name, item in dict(command["documents"]).items()
        }
        records, outcomes = gleif_seed_records(
            [valid_lei(str(lei)) for lei in command["leis"]], replay_fetch(documents)
        )
        if not records:
            raise ValueError("No register record could be rebuilt from the supplied documents")
        result = port.commit_gleif_seed(records)
        return {"commit": result, "outcomes": outcomes}
    if command["kind"] == "trade_name":
        document = _retained_page(store, str(command["run_id"]), str(command["url"]))
        require_current([document["source"]])
        batch = trade_name_batch(document, str(command["quote"]), str(command["entity_id"]), str(command["text"]))
        if not _whole_word(str(batch["evidence"][0]["quoted_text"]), str(command["text"])):
            raise ValueError("The retained span does not contain the trade name")
        return {"commit": port.commit_corpus_batch(batch)}
    raise ValueError("Unsupported register command")


def process_registry_commands(
    commands: Path,
    receipts: Path,
    store: RunStore,
    port: RegistryPort,
    require_current: Callable[[list[Mapping[str, Any]]], None],
) -> None:
    """Committer side: each queued command is committed once and receives a durable receipt."""
    pending = sorted((commands / _DIRECTORY).glob("*.json")) if (commands / _DIRECTORY).is_dir() else []
    for path in pending[:20]:
        receipt = receipts / _DIRECTORY / path.name
        if receipt.exists():
            continue
        command = json.loads(path.read_text())
        try:
            result = _execute(command, store, port, require_current)
            outcome: dict[str, Any] = {"status": "committed", "result": result, "error": None}
        except Exception as error:
            outcome = {
                "status": "failed",
                "result": None,
                "error": str(error) if isinstance(error, ValueError) else "Database commit failed",
            }
        receipt.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(receipt, {"command_id": str(command.get("command_id")), "kind": command.get("kind"), **outcome})
