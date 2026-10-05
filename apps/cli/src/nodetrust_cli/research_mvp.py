"""Capability-separated deterministic GLEIF research workers for the local MVP."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from nodetrust_orchestration import ArtifactMailbox

from .seed import _commit, _document, _record

_MAX_BYTES = 1_048_576
_ROOT = Path(os.environ.get("NODETRUST_MVP_MAILBOX_ROOT", "/var/lib/nodetrust/mailboxes/research-task"))


def _mailbox() -> ArtifactMailbox:
    return ArtifactMailbox(_ROOT, max_artifact_bytes=_MAX_BYTES)


def _lookup_lei(name: str) -> str | None:
    endpoint = (
        "https://api.gleif.org/api/v1/lei-records?filter%5Bentity.legalName%5D="
        + quote(name)
        + "&page%5Bsize%5D=20"
    )
    with urlopen(Request(endpoint, headers={"Accept": "application/vnd.api+json"}), timeout=20) as response:  # noqa: S310
        payload = response.read(_MAX_BYTES + 1)
    if len(payload) > _MAX_BYTES:
        raise ValueError("GLEIF name-search response exceeds source bound")
    data = json.loads(payload).get("data", [])
    if not isinstance(data, list):
        return None
    requested = _normalise_legal_name(name)
    fallback: str | None = None
    for candidate in data:
        if not isinstance(candidate, Mapping):
            continue
        lei = candidate.get("id")
        if not isinstance(lei, str) or len(lei) != 20 or not lei.isalnum():
            continue
        fallback = fallback or lei
        attributes = candidate.get("attributes")
        entity = attributes.get("entity") if isinstance(attributes, Mapping) else None
        legal_name = entity.get("legalName") if isinstance(entity, Mapping) else None
        candidate_name = legal_name.get("name") if isinstance(legal_name, Mapping) else None
        if isinstance(candidate_name, str) and _normalise_legal_name(candidate_name) == requested:
            return lei
    return fallback


def _normalise_legal_name(value: str) -> str:
    """Compare register names without letting case or incidental spacing change identity."""

    return " ".join(value.casefold().split())


def produce_once() -> int:
    mailbox = _mailbox()
    lease = mailbox.claim_next(target_actor="mvp-register-researcher", owner_id="mvp-register-researcher")
    if lease is None:
        return 0
    try:
        payload = json.loads(mailbox.read_payload(lease, owner_id="mvp-register-researcher"))
        name = payload.get("name") if isinstance(payload, dict) else None
        if not isinstance(name, str):
            raise ValueError("research request malformed")
        lei = _lookup_lei(name)
        if lei is not None:
            record = _record(lei, _document(lei, from_cache=False), from_cache=False)
            encoded = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
            mailbox.publish(message_type="MvpGleifRecord", payload=encoded, producer_id="mvp-register-researcher", target_actor="mvp-register-committer", entity_id=lei, ordering_key=lei)
        mailbox.complete(lease, owner_id="mvp-register-researcher")
        return 1
    except Exception:
        mailbox.release(lease, owner_id="mvp-register-researcher")
        raise


def commit_once() -> int:
    mailbox = _mailbox()
    lease = mailbox.claim_next(target_actor="mvp-register-committer", owner_id="mvp-register-committer")
    if lease is None:
        return 0
    try:
        payload = json.loads(mailbox.read_payload(lease, owner_id="mvp-register-committer"))
        if not isinstance(payload, dict):
            raise ValueError("GLEIF record malformed")
        _commit([payload])
        mailbox.complete(lease, owner_id="mvp-register-committer")
        return 1
    except Exception:
        mailbox.release(lease, owner_id="mvp-register-committer")
        raise


def main() -> None:
    mode = os.environ.get("NODETRUST_MVP_RESEARCH_ROLE", "")
    operation = produce_once if mode == "producer" else commit_once if mode == "committer" else None
    if operation is None:
        raise SystemExit("NODETRUST_MVP_RESEARCH_ROLE must be producer or committer")
    while operation():
        pass


if __name__ == "__main__":
    main()
