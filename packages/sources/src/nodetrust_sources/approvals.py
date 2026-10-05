"""Workspace retention approvals. Approval never establishes source authority or identity."""

from __future__ import annotations

import fcntl
import hashlib
import ipaddress
import json
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

from nodetrust_contracts import SourceApprovalRequest, SourcePolicyEntry, SourceRevocationRequest

from .mcp_registry import reference_source_marker
from .registry import web_source_registry


def approval_path(root: Path | None = None) -> Path:
    configured = os.environ.get("NODETRUST_SOURCE_APPROVALS")
    if configured:
        return Path(configured)
    ingestion = os.environ.get("NODETRUST_WORKBENCH_INGEST_CONFIG")
    base = (
        Path(ingestion).parent
        if ingestion
        else root or Path(os.environ.get("NODETRUST_WORKBENCH_ROOT", "artifacts/workbench"))
    )
    return base / "source-approvals.json"


def normalized_domain(value: str) -> str:
    host = value.strip().lower().encode("idna").decode("ascii")
    if (
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host)
        or "." not in host
        or any(
            not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
            for label in host.split(".")
        )
        or host.endswith((".local", ".internal", ".localhost"))
        or host == "metadata.google.internal"
        or reference_source_marker(host)
    ):
        raise ValueError(
            "Use an exact public website domain; private and reference-only sources cannot be approved"
        )
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    raise ValueError("Approve a website domain, not an IP address")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _active(entry: Mapping[str, Any]) -> bool:
    expiry = entry["request"]["expires_at"]
    return entry["status"] == "active" and (
        expiry is None or datetime.fromisoformat(expiry.replace("Z", "+00:00")) > datetime.now(UTC)
    )


class SourceApprovals:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _read(self) -> list[dict[str, Any]]:
        return list(json.loads(self.path.read_text())) if self.path.exists() else []

    def _write(self, rows: list[dict[str, Any]]) -> None:
        temporary = self.path.with_name(f".{uuid4()}.tmp")
        with temporary.open("x") as stream:
            os.chmod(temporary, 0o600)
            json.dump(rows, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(self.path)

    def entries(self) -> list[SourcePolicyEntry]:
        entries = []
        for host, source in web_source_registry().items():
            legal = source.get("legal", {})
            assert isinstance(legal, dict)
            entries.append(
                SourcePolicyEntry.model_validate(
                    {
                        "policy_id": "configured:" + host,
                        "domain": host,
                        "origin": "configured"
                        if os.environ.get("NODETRUST_SOURCE_REGISTRY")
                        else "built_in",
                        "status": "active"
                        if cast(dict[str, Any], source.get("status", {})).get("state") == "active"
                        and legal.get("terms", {}).get("status") == "accepted"
                        else "restricted",
                        "source_id": source["source_id"],
                        "terms_url": legal.get("access", {}).get("terms_url"),
                        "request": None,
                        "reviewed_at": legal.get("terms", {}).get("reviewed_at"),
                        "revoked_at": None,
                        "revoked_by": None,
                        "revocation_reason": None,
                    }
                )
            )
        for row in self._read():
            entry = dict(row["entry"])
            if entry["status"] == "active" and not _active(entry):
                entry["status"] = "expired"
            entries.append(SourcePolicyEntry.model_validate(entry))
        return entries

    def approve(self, request: SourceApprovalRequest) -> SourcePolicyEntry:
        domain = normalized_domain(request.domain)
        publisher = normalized_domain(request.publisher_domain)
        if request.original_publication_confirmed is not True:
            raise ValueError("Identify the original publisher before approving evidence use")
        terms = urlsplit(request.terms_url)
        if (
            terms.scheme not in {"http", "https"}
            or not terms.hostname
            or terms.username
            or terms.password
        ):
            raise ValueError("Provide a public HTTP(S) terms or permission URL without credentials")
        normalized_domain(terms.hostname)
        if request.confirmed is not True or request.retention != "project_lifetime":
            raise ValueError("Confirm permission to retain evidence for the project lifetime")
        expires = request.expires_at
        if expires and (expires.tzinfo is None or expires <= datetime.now(UTC)):
            raise ValueError("Approval expiry must be a future timezone-aware date")
        if domain in web_source_registry():
            raise ValueError(
                "A maintained source policy already exists; custom approvals cannot override it"
            )
        from .web import check_robots

        check_robots("https://" + domain + "/")
        with self.locked():
            rows = self._read()
            active = next(
                (r for r in rows if r["entry"]["domain"] == domain and _active(r["entry"])), None
            )
            if active:
                if active["entry"]["request"] == {
                    **request.model_dump(mode="json"),
                    "domain": domain,
                    "publisher_domain": publisher,
                }:
                    return SourcePolicyEntry.model_validate(active["entry"])
                raise ValueError("Revoke the existing custom approval before replacing it")
            identifier, reviewed = str(uuid4()), _now()
            entry = SourcePolicyEntry.model_validate(
                {
                    "policy_id": identifier,
                    "source_id": identifier,
                    "domain": domain,
                    "origin": "custom",
                    "status": "active",
                    "request": {
                        **request.model_dump(mode="json"),
                        "domain": domain,
                        "publisher_domain": publisher,
                    },
                    "terms_url": request.terms_url,
                    "reviewed_at": reviewed,
                    "revoked_at": None,
                    "revoked_by": None,
                    "revocation_reason": None,
                }
            )
            rows.append({"entry": entry.model_dump(mode="json"), "source": _custom_source(entry)})
            self._write(rows)
            return entry

    def revoke(self, identifier: str, request: SourceRevocationRequest) -> SourcePolicyEntry:
        with self.locked():
            rows = self._read()
            row = next((r for r in rows if r["entry"]["policy_id"] == identifier), None)
            if row is None:
                raise KeyError("Custom source approval not found")
            if row["entry"]["status"] != "revoked":
                row["entry"].update(
                    status="revoked",
                    revoked_at=_now(),
                    revoked_by=request.reviewer,
                    revocation_reason=request.reason,
                )
                self._write(rows)
            return SourcePolicyEntry.model_validate(row["entry"])

    def lookup(self, host: str) -> dict[str, Any] | None:
        maintained = web_source_registry()
        if host in maintained:
            return dict(maintained[host])
        for row in reversed(self._read()):
            if row["entry"]["domain"] == host and _active(row["entry"]):
                return dict(row["source"])
        return None

    def revision(self) -> str:
        entries = [entry.model_dump(mode="json") for entry in self.entries()]
        return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()[:16]

    def require_claim_scope(
        self,
        records: Sequence[Mapping[str, Any]],
        claims: Sequence[Mapping[str, Any]],
        evidence: Sequence[Mapping[str, Any]],
    ) -> None:
        custom = {
            source["source_id"]: {item["predicate"] for item in source["predicate_authority"]}
            for source in records
            if str(source.get("source_key", "")).startswith("custom-web-")
        }
        by_evidence = {item["evidence_id"]: item["source_id"] for item in evidence}
        by_source = {source["source_id"]: source for source in records}
        official_predicates = {
            "DESIGNATED_BY",
            "FINED_BY",
            "SETTLED_WITH",
            "BANNED_BY",
            "DEBARRED_BY",
            "SUBJECT_TO_PROCEEDING_BY",
        }
        for claim in claims:
            if claim["predicate"] in official_predicates:
                relevant = [by_source[by_evidence[eid]] for eid in claim["evidence_ids"]]
                if not any(
                    source.get("eligibility", {}).get("source_class") == "primary"
                    and any(
                        item["predicate"] == claim["predicate"]
                        and item["authority"] == "authoritative"
                        for item in source.get("predicate_authority", [])
                    )
                    for source in relevant
                ):
                    raise ValueError(
                        "Official sanctions and enforcement findings require an authoritative primary publication"
                    )
            for evidence_id in claim["evidence_ids"]:
                source_id = by_evidence[evidence_id]
                if source_id in custom and claim["predicate"] not in custom[source_id]:
                    raise ValueError(
                        "A claim is outside its custom source approval's relationship scope"
                    )

    def require_current(self, records: Sequence[Mapping[str, Any]]) -> None:
        rows = self._read()
        for source in records:
            if not str(source.get("source_key", "")).startswith("custom-web-"):
                continue
            row = next(
                (r for r in rows if r["entry"]["source_id"] == source.get("source_id")), None
            )
            if row is None or not _active(row["entry"]) or row["source"] != source:
                raise ValueError(
                    "Custom source approval is revoked, expired or changed; refresh evidence under an active policy"
                )


def _custom_source(entry: SourcePolicyEntry) -> dict[str, Any]:
    request = entry.request
    assert request is not None
    reviewed = entry.reviewed_at
    return {
        "source_id": entry.source_id,
        "source_key": "custom-web-" + entry.policy_id,
        "source_version": 1,
        "name": entry.domain,
        "kind": "website",
        "adapter": {"adapter_id": "web-fetch", "adapter_version": "1.0.0", "transport": "html"},
        "eligibility": {
            "source_class": "corroborating",
            "producer_use": "evidence",
            "policy_version": "custom-retention-1",
            "reason": "Workspace retention permission recorded; no authority granted.",
        },
        "predicate_authority": [
            {"predicate": predicate, "authority": "corroborating"}
            for predicate in request.predicates
        ],
        "independence": {
            "state": "known",
            "derivation": "origin",
            "independence_group": "publisher:" + request.publisher_domain,
            "source_family": request.publisher_domain,
            "origin_source_ids": [entry.source_id],
            "derived_from_source_ids": [],
            "assessment_method": "declared",
            "policy_version": "custom-retention-1",
            "unknown_reason": None,
        },
        "legal": {
            "access": {
                "classification": "public",
                "content_login_required": False,
                "terms_url": request.terms_url,
            },
            "licence": {
                "state": "known",
                "identifier": "workspace-permission:" + entry.policy_id,
                "name": "Operator-recorded retention permission",
                "terms_url": request.terms_url,
                "redistribution": "citation_only",
                "retention": "project_lifetime",
                "attribution_required": True,
                "unknown_reason": None,
            },
            "robots": {
                "state": "respected",
                "checked_at": reviewed,
                "user_agent": "NodeTrust",
                "unknown_reason": None,
            },
            "terms": {
                "status": "accepted",
                "url": request.terms_url,
                "version": entry.policy_id,
                "reviewed_at": reviewed,
                "unknown_reason": None,
            },
        },
        "coverage": {
            "jurisdiction_scope": "unknown",
            "jurisdictions": [],
            "jurisdiction_unknown_reason": "Not established by retention approval",
            "languages": [],
            "language_unknown_reason": "Not established by retention approval",
        },
        "validity": {
            "valid_from": reviewed,
            "valid_from_unknown_reason": None,
            "valid_to": request.model_dump(mode="json")["expires_at"],
            "valid_to_state": "known" if request.expires_at else "open",
            "valid_to_unknown_reason": None,
        },
        "status": {"state": "active", "reason": None},
    }
