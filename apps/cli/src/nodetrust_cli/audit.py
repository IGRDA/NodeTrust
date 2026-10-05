"""Citation-chain-preserving audit export without a second evidence representation."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast
from uuid import UUID

from nodetrust_contracts import CitationChain


class AuditServices(Protocol):
    """The one read-only capability needed to export an audit chain."""

    def export_audit(self, *, citation_chain_id: UUID) -> Mapping[str, object]: ...


def export_audit(
    services: object,
    *,
    citation_chain_id: str,
    output_path: str,
    output_format: str,
) -> Mapping[str, object]:
    """Fetch, validate, and serialize one retained citation chain exactly."""

    try:
        chain_id = UUID(citation_chain_id)
    except ValueError as error:
        raise ValueError("citation_chain_id must be a UUID") from error
    chain = CitationChain.model_validate(
        cast(AuditServices, services).export_audit(citation_chain_id=chain_id)
    )
    destination = Path(output_path)
    if output_format == "json":
        destination.write_text(
            json.dumps(chain.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    elif output_format == "pdf":
        destination.write_bytes(_citation_pdf(chain))
    else:
        raise ValueError("audit export format must be json or pdf")
    return {
        "citation_chain_id": str(chain.citation_chain_id),
        "format": output_format,
        "output": str(destination),
        "status": "exported",
    }


def _citation_pdf(chain: CitationChain) -> bytes:
    """Render a compact portable audit record using PDF's base Helvetica font."""

    lines = (
        "NodeTrust citation-chain audit export",
        f"Citation chain: {chain.citation_chain_id}",
        f"Fact: {chain.fact.fact_id} version {chain.fact.version_no}",
        f"Assertion: {chain.assertion.text}",
        f"As of: {chain.as_of.isoformat()}",
        f"Belief as of: {chain.belief_as_of.isoformat()}",
        f"Evidence spans: {len(chain.evidence_spans)}",
        f"Document versions: {len(chain.document_versions)}",
        f"Sources: {len(chain.sources)}",
        f"Completed run: {chain.run.run_id}",
        f"Chain digest: {chain.chain_digest}",
    )
    commands = ["BT", "/F1 11 Tf", "72 760 Td"]
    for index, line in enumerate(lines):
        if index:
            commands.append("0 -22 Td")
        commands.append(f"({_pdf_text(line)}) Tj")
    commands.append("ET")
    stream = "\n".join(commands).encode("latin-1", "replace")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    document = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, content in enumerate(objects, start=1):
        offsets.append(len(document))
        document.extend(f"{index} 0 obj\n".encode())
        document.extend(content)
        document.extend(b"\nendobj\n")
    startxref = len(document)
    document.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        document.extend(f"{offset:010d} 00000 n \n".encode())
    document.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{startxref}\n%%EOF\n".encode())
    return bytes(document)


def _pdf_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
