"""Knowledge Steward: evidence proposals and authorized ingestion handoffs, never fact writes."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
from collections.abc import Mapping
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

from nodetrust_contracts import KnowledgeProposal, ResearchRunRequest, WorkbenchRun

from .workbench import RunStore, atomic_json

ROLLBACK_PLAN = (
    "Add to database prepares and validates a frozen batch without publishing facts. "
    "Confirm commits that reviewed batch atomically; Cancel discards it. Previews expire after one hour. "
    "Undo closes the batch's belief versions and restores previous versions, preserving evidence and audit history. "
    "Later changes to related knowledge block automatic undo and require a correction. "
    "Graph synchronization follows the PostgreSQL transaction through its outbox."
)


class _EvidenceText(HTMLParser):
    def __init__(self, raw: str) -> None:
        super().__init__(convert_charrefs=False)
        self.raw = raw
        self.lines = [0]
        for index, character in enumerate(raw):
            if character == "\n":
                self.lines.append(index + 1)
        self.characters: list[str] = []
        self.positions: list[tuple[int, int]] = []
        self.hidden = 0

    def append(self, text: str, start: int, end: int) -> None:
        if self.hidden:
            return
        for character in text:
            value = " " if character.isspace() else character
            if value == " " and (not self.characters or self.characters[-1] == " "):
                continue
            self.characters.append(value)
            self.positions.append((start, end))

    def source_offset(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1
        self.append(
            " ", self.source_offset(), self.source_offset() + len(self.get_starttag_text() or "")
        )

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self.hidden = max(0, self.hidden - 1)
        self.append(" ", self.source_offset(), self.source_offset() + len(tag) + 3)

    def handle_data(self, data: str) -> None:
        start = self.source_offset()
        for index, character in enumerate(data):
            self.append(character, start + index, start + index + 1)

    def handle_entityref(self, name: str) -> None:
        value = "&" + name + ";"
        self.append(html.unescape(value), self.source_offset(), self.source_offset() + len(value))

    def handle_charref(self, name: str) -> None:
        value = "&#" + name + ";"
        self.append(html.unescape(value), self.source_offset(), self.source_offset() + len(value))


def retained_quote(text: str, quote: str) -> str | None:
    """Resolve layout whitespace only, returning the unchanged retained substring."""
    if not quote.strip():
        return None
    if quote in text:
        return quote
    pattern = r"\s+".join(re.escape(token) for token in quote.split())
    matched = re.search(pattern, text)
    return matched.group(0) if matched else None


def source_span(raw: str, quote: str) -> tuple[int, int] | None:
    """Map displayed HTML text to an exact span in the retained source, including markup."""
    if not quote.strip():
        return None
    if quote in raw:
        start = raw.index(quote)
        return start, start + len(quote)
    parser = _EvidenceText(raw)
    parser.feed(raw)
    normalized = " ".join(quote.split())
    start = "".join(parser.characters).find(normalized)
    if start < 0:
        return None
    return parser.positions[start][0], parser.positions[start + len(normalized) - 1][1]


def evidence_reference(document_version_id: str, start: int, end: int, *, ingestion_run_id: str) -> str:
    """One evidence record per span and preparation. A span is judged afresh by every
    preparation, and a committed judgement is kept after undo for audit, so preparing the same
    quote again (after an undo, or from another investigation) must not reuse its identity."""
    from .signing import canonicalize_rfc8785

    identity: dict[str, Any] = {
        "document_version_id": document_version_id,
        "start_offset": start,
        "end_offset": end,
        "ingestion_run_id": ingestion_run_id,
    }
    return str(
        uuid5(UUID("a22d1257-f6ed-59b3-90f9-87ebda1002da"), canonicalize_rfc8785(identity).decode())
    )


def retained_documents(store: RunStore, run_id: str) -> dict[str, dict[str, Any]]:
    return {
        doc["url"]: doc
        for path in sorted(store.directory(run_id).glob("document-*.json"))
        if isinstance(doc := json.loads(path.read_text()), dict)
    }


def evidence_digest(documents: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(documents, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class KnowledgeSteward:
    def __init__(self, store: RunStore) -> None:
        self.store = store

    def propose(
        self, run_id: str, report: Mapping[str, Any], documents: Mapping[str, Any]
    ) -> KnowledgeProposal:
        findings = []
        blockers: set[str] = set()
        for finding in report.get("findings", []):
            retained = documents.get(finding.get("url"))
            if (
                not retained
                or not finding.get("quote", "").strip()
                or finding["quote"] not in retained["text"]
            ):
                continue
            document = retained["document"]
            eligible = bool(retained.get("source")) and not retained.get("preview_only")
            if not eligible:
                blockers.add(
                    retained.get(
                        "ingestion_blocker", "A source policy must be approved before ingestion."
                    )
                )
            if source_span(retained.get("raw_text", retained["text"]), finding["quote"]) is None:
                blockers.add(
                    "A quoted finding could not be matched to its retained source. Re-run research before ingesting."
                )
            findings.append(
                {
                    **finding,
                    "document_version_id": document["document_version_id"],
                    "fetched_at": document["fetched_at"],
                    "published_at": document.get("published_at"),
                    "ingestion_eligible": eligible,
                }
            )
        if not findings:
            blockers.add(
                "No supported findings are available to add. Gather source evidence first."
            )
        digest = hashlib.sha256(
            json.dumps(
                {"findings": findings, "evidence_digest": evidence_digest(documents)},
                sort_keys=True,
            ).encode()
        ).hexdigest()
        proposal = KnowledgeProposal.model_validate(
            {
                "run_id": run_id,
                "proposal_hash": digest,
                "status": "proposed",
                "findings": findings,
                "blockers": sorted(blockers),
                "ingestion_run_id": None,
                "rollback_plan": ROLLBACK_PLAN,
                "decision": "Suggest adding these supported findings after your approval and independent adjudication."
                if findings
                else "More research is needed before proposing database changes.",
            }
        )
        path = self.store.directory(run_id) / "proposal.json"
        existing = json.loads(path.read_text()) if path.exists() else None
        refreshable = existing is None or (
            existing["status"] == "proposed"
            and existing["proposal_hash"] == digest
            and existing["blockers"] != proposal.blockers
        )
        if refreshable:
            atomic_json(
                path,
                {**proposal.model_dump(mode="json"), "evidence_digest": evidence_digest(documents)},
            )
            self.store.event(
                run_id,
                "knowledge_steward",
                "knowledge_proposal",
                proposal.decision,
                {"findings": len(findings), "blockers": sorted(blockers), "proposal_hash": digest},
            )
        return self.get(run_id, ingestion_ready=True)

    def _read(self, run_id: str) -> dict[str, Any]:
        self.store.get(run_id)
        path = self.store.directory(run_id) / "proposal.json"
        if not path.exists():
            raise KeyError("No knowledge proposal is available for this run")
        return dict(json.loads(path.read_text()))

    def get(
        self, run_id: str, *, ingestion_ready: bool, ingestion_reason: str | None = None
    ) -> KnowledgeProposal:
        data = self._read(run_id)
        data.pop("evidence_digest", None)
        command = data.pop("command", None)
        data["blockers"] = [
            reason.replace(
                "Source policy has not been approved for retained database evidence:",
                "No retention approval configured for this website:",
                1,
            )
            for reason in data["blockers"]
        ]
        if not ingestion_ready:
            data["blockers"].append(
                ingestion_reason
                or "The isolated signer/committer ingestion connection is not configured."
            )
        if data["ingestion_run_id"]:
            child = self.store.get(data["ingestion_run_id"])
            result = child.result.model_dump(mode="json") if child.result else {}
            if child.status == "failed":
                data["decision"] = "Preparation failed before confirmation: " + (
                    child.error or "The ingestion worker could not prepare this batch."
                )
            receipts = Path(
                os.environ.get("NODETRUST_WORKBENCH_RECEIPTS", str(self.store.root / "receipts"))
            )
            path = receipts / (child.run_id + ".json")
            receipt = json.loads(path.read_text()) if path.exists() else result
            matches = (
                receipt.get("run_id") == child.run_id
                and result.get("claimset_id") is not None
                and receipt.get("claimset_id") == result["claimset_id"]
                and receipt.get("ingestion_config_hash") == result.get("ingestion_config_hash")
            )
            if data["status"] not in {"cancelled", "dismissed"}:
                data["status"] = {
                    "queued": "queued",
                    "running": "preparing",
                    "completed": "committed",
                    "cancelled": "cancelled",
                    "failed": "failed",
                    "partial": "failed",
                }[child.status]
            if matches and receipt.get("batch_hash"):
                data["transaction"] = {
                    key: receipt.get(key)
                    for key in (
                        "batch_hash",
                        "status",
                        "expires_at",
                        "graph_status",
                        "changes",
                        "decisions",
                        "follow_up_count",
                        "error",
                    )
                }
                if data["status"] not in {"cancelled", "dismissed"}:
                    data["status"] = receipt["status"]
                    if (
                        command
                        and command.get("run_id") == child.run_id
                        and receipt.get("command_id") != command["command_id"]
                        and (
                            Path(os.environ.get("NODETRUST_WORKBENCH_COMMANDS", ""))
                            / (command["command_id"] + ".json")
                        ).is_file()
                    ):
                        data["status"] = {
                            "confirm": "confirming",
                            "undo": "undoing",
                            "cancel": "cancelling",
                        }[command["action"]]
                    data["decision"] = {
                        "prepared": "Validation passed. Review the exact changes, then Confirm or Cancel. Nothing has been added yet.",
                        "confirming": "Your confirmation is queued with the isolated committer.",
                        "committed": "The reviewed batch was committed atomically. Undo is available if related knowledge has not changed.",
                        "undoing": "Your undo request is queued; the committer will check for later changes first.",
                        "undone": "The batch was undone. Evidence and audit history have been preserved.",
                        "cancelled": "The prepared batch was cancelled without publishing facts.",
                    }.get(data["status"], data["decision"])
        return KnowledgeProposal.model_validate(data)

    def refresh_evidence(self, run_id: str, policy_revision: str) -> WorkbenchRun:
        parent = self.store.get(run_id)
        if parent.status not in {"completed", "partial", "failed", "cancelled"}:
            raise ValueError("Wait for this research run to finish")
        execution = (
            parent.execution_config.model_dump(mode="json") if parent.execution_config else {}
        )
        execution.pop("knowledge_proposal", None)
        execution.pop("brain_follow_up", None)
        # Re-read exactly the pages this run already found, under the current policies: an
        # approval changes what may be retained, not what needs to be discovered. The findings
        # are carried over too, so an approval never loses them to a fresh (nondeterministic)
        # extraction; the worker keeps each one whose quote is still on the re-read page.
        pages = list(retained_documents(self.store, run_id))
        report = parent.result.model_dump(mode="json") if parent.result else {}
        if pages and report.get("findings"):
            execution["evidence_refresh"] = {
                "answer": report.get("answer", ""),
                "findings": report["findings"],
                "open_questions": report.get("open_questions", []),
            }
        recapture = (
            {
                "source_mode": "urls",
                "urls": pages,
                "strategy": "focused",
                "max_documents": len(pages),
            }
            if pages
            else {}
        )
        child = self.store.submit(
            ResearchRunRequest.model_validate(
                {
                    **parent.request.model_dump(mode="json"),
                    **recapture,
                    "output_mode": "preview",
                    "workflow": "research",
                    "parent_run_id": run_id,
                    "conversation_id": parent.request.conversation_id or run_id,
                    "idempotency_key": f"source-refresh:{run_id}:{policy_revision}",
                }
            ),
            execution_config=execution,
        )
        self.store.event(
            run_id,
            "knowledge_steward",
            "source_refresh",
            "Evidence refresh requested under current source policies; existing evidence is unchanged.",
            {"research_run_id": child.run_id, "policy_revision": policy_revision, "pages": len(pages)},
        )
        return child

    def research_missing_information(self, run_id: str) -> WorkbenchRun:
        parent = self.store.get(run_id)
        if parent.status not in {"completed", "partial"}:
            raise ValueError("Wait for research to finish before researching missing information")
        proposal = self.get(run_id, ingestion_ready=True)
        transaction = proposal.transaction
        if not transaction:
            raise ValueError(
                "Prepare and validate the proposal before researching adjudication gaps"
            )
        decisions = [item.model_dump(mode="json") for item in transaction.decisions]
        gaps = [
            decision
            for decision in decisions
            if decision.get("disposition") in {"abstain", "reject", "follow_up"}
        ]
        if not gaps:
            raise ValueError("No adjudication gaps are available for follow-up research")
        from .research_gaps import VERSION, original_question, research_objectives

        findings = [finding.model_dump(mode="json") for finding in proposal.findings]
        documents = retained_documents(self.store, run_id)
        refs = {}
        for index, finding in enumerate(findings):
            document = documents.get(finding["url"])
            if document:
                span = source_span(document.get("raw_text", document["text"]), finding["quote"])
                if span:
                    refs[index] = evidence_reference(
                        finding["document_version_id"],
                        *span,
                        ingestion_run_id=str(proposal.ingestion_run_id),
                    )
        execution = (
            parent.execution_config.model_dump(mode="json") if parent.execution_config else {}
        )
        execution.pop("knowledge_proposal", None)
        previous = execution.get("research_follow_up", {})
        question = original_question(previous.get("original_question", parent.request.question))
        execution["research_follow_up"] = {
            "version": VERSION,
            "original_question": question,
            "proposal_run_id": run_id,
            "batch_hash": transaction.batch_hash,
            "objectives": research_objectives(gaps, findings, refs),
            "previous_findings": findings,
            "source_urls": list(dict.fromkeys(finding["url"] for finding in findings)),
        }
        child = self.store.submit(
            ResearchRunRequest.model_validate(
                {
                    **parent.request.model_dump(mode="json"),
                    "question": "Find stronger evidence: " + question,
                    "workflow": "research",
                    "output_mode": "preview",
                    "parent_run_id": run_id,
                    "conversation_id": parent.request.conversation_id or run_id,
                    "idempotency_key": f"knowledge-followup:{VERSION}:{run_id}:{transaction.batch_hash[:16]}",
                    "researcher_instructions": parent.request.researcher_instructions,
                }
            ),
            execution_config=execution,
        )
        self.store.event(
            run_id,
            "knowledge_steward",
            "research_follow_up",
            "Missing-information research requested. The database batch is unchanged.",
            {"research_run_id": child.run_id, "batch_hash": transaction.batch_hash},
        )
        return child

    def decide(
        self,
        run_id: str,
        *,
        proposal_hash: str,
        action: str,
        ingestion_ready: bool,
        batch_hash: str | None = None,
    ) -> KnowledgeProposal:
        directory = self.store.directory(run_id)
        decision_lock = directory / "proposal-lock"
        decision_lock.mkdir(exist_ok=True)
        with self.store.lock(decision_lock):
            data = self._read(run_id)
            if data["proposal_hash"] != proposal_hash:
                raise ValueError("Proposal changed; reload and review the current findings")
            proposal = self.get(run_id, ingestion_ready=ingestion_ready)
            if action in {"confirm", "undo"} or (action == "cancel" and proposal.transaction):
                transaction = proposal.transaction
                if not transaction or not batch_hash or transaction.batch_hash != batch_hash:
                    raise ValueError(
                        "Reload and review the prepared database batch before deciding"
                    )
                if data["status"] in {"dismissed", "cancelled"}:
                    raise ValueError("This proposal was cancelled")
                expected = {"confirm": "prepared", "cancel": "prepared", "undo": "committed"}[
                    action
                ]
                if proposal.status != expected:
                    raise ValueError(
                        "Wait for the pending action or reload the current database change state"
                    )
                commands = os.environ.get("NODETRUST_WORKBENCH_COMMANDS")
                if not commands:
                    raise ValueError("The operator command connection is not configured")
                command_id = str(uuid4())
                command = {
                    "command_id": command_id,
                    "run_id": proposal.ingestion_run_id,
                    "batch_hash": batch_hash,
                    "action": action,
                }
                command_root = Path(commands)
                command_root.mkdir(parents=True, exist_ok=True)
                data["command"] = command
                # Persist intent before publication; a retry can safely publish a new idempotent action.
                atomic_json(directory / "proposal.json", data)
                atomic_json(command_root / (command_id + ".json"), command)
            elif action in {"dismiss", "cancel"}:
                if proposal.ingestion_run_id:
                    if proposal.transaction or proposal.status == "committed":
                        raise ValueError(
                            "Use Cancel for a prepared batch or Undo for committed changes"
                        )
                    if not self.store.cancel_queued(proposal.ingestion_run_id):
                        self.store.cancel(proposal.ingestion_run_id)
                data["status"] = "cancelled" if proposal.ingestion_run_id else "dismissed"
                data["decision"] = "You dismissed this proposal; no new ingestion will be started."
            elif action in {"prepare", "approve"}:
                # A cancelled or undone batch can be prepared again from the same retained
                # evidence: no new research, a fresh independent adjudication, and a new batch
                # identity. Undo followed by prepare is how a wrongly linked batch is corrected.
                reprepare = proposal.status in {"cancelled", "undone"} and bool(
                    proposal.ingestion_run_id
                )
                if proposal.ingestion_run_id and not reprepare:
                    previous = self.store.get(proposal.ingestion_run_id)
                    submitted = previous.result.model_dump(mode="json") if previous.result else {}
                    if (
                        previous.status != "failed"
                        or (
                            submitted.get("claimset_id")
                            and submitted.get("failure_stage") not in {"verification", "adjudication"}
                        )
                        or proposal.transaction
                    ):
                        return proposal
                if proposal.status == "dismissed":
                    raise ValueError(
                        "A dismissed proposal cannot be approved; start a new research run"
                    )
                if proposal.blockers:
                    raise ValueError(" ".join(proposal.blockers))
                parent = self.store.get(run_id)
                if parent.status not in {"completed", "partial"}:
                    raise ValueError("Wait for research to finish before approving its proposal")
                if (
                    evidence_digest(retained_documents(self.store, run_id))
                    != data["evidence_digest"]
                ):
                    raise ValueError("Retained evidence changed; start a new research run")
                data["status"] = "approved"
                atomic_json(directory / "proposal.json", data)
                execution = (
                    parent.execution_config.model_dump(mode="json")
                    if parent.execution_config
                    else {}
                )
                execution["knowledge_proposal"] = {
                    "research_run_id": run_id,
                    "proposal_hash": proposal_hash,
                    "evidence_digest": data["evidence_digest"],
                }
                child = self.store.submit(
                    ResearchRunRequest.model_validate(
                        {
                            **parent.request.model_dump(mode="json"),
                            "workflow": "research",
                            "output_mode": "ingest",
                            "parent_run_id": run_id,
                            "idempotency_key": (
                                f"knowledge-reprepare:{proposal.ingestion_run_id}:{proposal_hash[:16]}"
                                if reprepare
                                else f"knowledge-retry:{proposal.ingestion_run_id}:{proposal_hash[:16]}"
                                if proposal.ingestion_run_id
                                else f"knowledge:{run_id}:{proposal_hash[:16]}"
                            ),
                        }
                    ),
                    execution_config=execution,
                )
                if reprepare:
                    data.pop("command", None)  # it decided the previous batch
                data.update(
                    status="queued",
                    ingestion_run_id=child.run_id,
                    decision="Preparing an independently adjudicated database preview. Nothing is written until you Confirm.",
                )
            else:
                raise ValueError("Unsupported proposal decision")
            atomic_json(directory / "proposal.json", data)
        self.store.event(
            run_id,
            "knowledge_steward",
            "proposal_" + action,
            data["decision"],
            {"ingestion_run_id": data["ingestion_run_id"]},
        )
        return self.get(run_id, ingestion_ready=ingestion_ready)
