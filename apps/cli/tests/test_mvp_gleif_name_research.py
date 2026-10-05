"""Regression coverage for evidence-backed GLEIF research by legal name.

The Researcher is deliberately a source-only actor: it can emit a structured
GLEIF record to the ledger, but it must work without any database credential.
"""

from __future__ import annotations

import json
from typing import Any

from nodetrust_cli import research_mvp


class _HttpResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _HttpResponse:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self, _: int) -> bytes:
        return self._payload


def test_mvp_research_prefers_case_and_spacing_insensitive_exact_legal_name(
    monkeypatch: Any,
) -> None:
    """An exact legal-name result wins over an earlier partial GLEIF result."""

    partial_lei = "11111111111111111111"
    exact_lei = "22222222222222222222"
    gleif_response: dict[str, object] = {
        "data": [
            {
                "id": partial_lei,
                "attributes": {"entity": {"legalName": {"name": "2x OpenAI ETF"}}},
            },
            {
                "id": exact_lei,
                "attributes": {"entity": {"legalName": {"name": "OPENAI OPCO, LLC"}}},
            },
        ]
    }

    def _urlopen(*_: object, **__: object) -> _HttpResponse:
        return _HttpResponse(gleif_response)

    monkeypatch.setattr(research_mvp, "urlopen", _urlopen)

    assert research_mvp._lookup_lei("  OpenAI   OpCo, LLC ") == exact_lei


def test_mvp_researcher_can_emit_a_record_without_a_database_credential(
    monkeypatch: Any,
) -> None:
    """The source actor uses only the ledger; the committer owns database access."""

    exact_lei = "22222222222222222222"
    request = {"name": "OpenAI OpCo, LLC"}
    published: list[dict[str, object]] = []

    class _Mailbox:
        def claim_next(self, **_: object) -> object:
            return object()

        def read_payload(self, _: object, **__: object) -> bytes:
            return json.dumps(request).encode("utf-8")

        def publish(self, **kwargs: object) -> None:
            published.append(dict(kwargs))

        def complete(self, _: object, **__: object) -> None:
            return None

        def release(self, _: object, **__: object) -> None:
            return None

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("NODETRUST_COMMIT_DATABASE_URL", raising=False)
    monkeypatch.setattr(research_mvp, "_mailbox", lambda: _Mailbox())
    monkeypatch.setattr(research_mvp, "_lookup_lei", lambda _: exact_lei)
    monkeypatch.setattr(research_mvp, "_document", lambda *_args, **_kwargs: {"data": {}})
    monkeypatch.setattr(
        research_mvp,
        "_record",
        lambda *_args, **_kwargs: {"lei": exact_lei, "document": "gleif"},
    )

    assert research_mvp.produce_once() == 1
    assert published == [
        {
            "message_type": "MvpGleifRecord",
            "payload": b'{"document":"gleif","lei":"22222222222222222222"}',
            "producer_id": "mvp-register-researcher",
            "target_actor": "mvp-register-committer",
            "entity_id": exact_lei,
            "ordering_key": exact_lei,
        }
    ]
