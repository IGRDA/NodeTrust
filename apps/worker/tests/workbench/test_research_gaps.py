"""Regression coverage for evidence-gap discovery, retained quotes and bounded retries."""

import json
from pathlib import Path
from typing import Any

import pytest
from nodetrust_contracts import ResearchGapPlan, ResearchRunRequest
from nodetrust_orchestration import RunStore
from nodetrust_worker.research_gaps import discovery_leads, follow_up_context
from nodetrust_worker.workbench import run_research

DIRECTORY = "https://publisher.example/leadership"
BIO = "https://publisher.example/jane-smith"
QUOTE = "Jane Smith is president of Example Limited."


def setup_gap(root: Path, source_mode: str = "web") -> tuple[RunStore, Any, dict[str, Any]]:
    store = RunStore(root)
    request = ResearchRunRequest.model_validate(
        dict(
            question="Find stronger evidence: Who runs Example?",
            source_mode=source_mode,
            urls=[DIRECTORY] if source_mode == "urls" else [],
            strategy="focused",
            model_id="one",
            judge_model_id="two",
            output_mode="preview",
            max_seconds=120,
            max_documents=2,
            max_cost_usd=None,
            parent_run_id=None,
            conversation_id=None,
            idempotency_key="parent",
        )
    )
    parent = store.submit(request)
    (store.directory(parent.run_id) / "document-1.json").write_text(
        json.dumps(
            {
                "url": DIRECTORY,
                "text": "Jane Smith President",
                "raw_text": '<a href="/jane-smith">Jane Smith biography</a><a href="javascript:alert(1)">Ignore</a>',
                "document": {"document_version_id": "d1"},
            }
        )
    )
    context: dict[str, Any] = dict(
        proposal_run_id=parent.run_id,
        original_question="Who runs Example?",
        source_urls=[DIRECTORY],
        previous_findings=[
            dict(statement="Jane runs Example", url=DIRECTORY, quote="Jane Smith President")
        ],
        objectives=[
            dict(
                title="Identify parties",
                instruction="Find both parties and their relationship",
                findings=[
                    dict(
                        statement="Jane Smith runs Example",
                        url=DIRECTORY,
                        quote="Jane Smith President",
                    )
                ],
            )
        ],
    )
    run = store.submit(
        request.model_copy(update={"idempotency_key": "child", "parent_run_id": parent.run_id}),
        execution_config={"research_follow_up": context},
    )
    return store, run, context


@pytest.mark.parametrize("mode", ["web", "urls"])
def test_follow_up_plans_short_queries_uses_source_port_and_preserves_url_limits(
    tmp_path: Path, mode: str
) -> None:
    store, run, context = setup_gap(tmp_path, mode)
    searched: list[str] = []
    fetched: list[str] = []

    class Sources:
        def search(self, query: str, limit: int = 10) -> list[str]:
            assert mode != "urls"
            searched.append(query)
            return [BIO]

        def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
            url = str(request["url"])
            fetched.append(url)
            return dict(
                url=url,
                text=QUOTE,
                document=dict(
                    document_version_id="d2",
                    content_digest="sha256:abc",
                    published_at=None,
                    fetched_at=world_clock["as_of"],
                ),
            )

    class Models:
        usage: list[dict[str, Any]] = []
        reports = 0

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            assert (
                role == "extractor"
            )  # Valid frozen runtime binding; researcher is not a model role.
            if schema is ResearchGapPlan:
                return {
                    "queries": [
                        "Jane Smith Example official biography",
                        '{"internal": "bad query"}',
                    ],
                    "source_urls": [BIO, "https://invented.example"],
                }
            self.reports += 1
            if self.reports == 2:
                assert "no verifiable citations" in prompt
            return dict(
                answer=QUOTE,
                findings=[
                    dict(
                        statement=QUOTE,
                        quote="Jane Smith" if self.reports == 1 else QUOTE,
                        named_parties=["Jane Smith", "Example Limited"],
                        url=fetched[-1],
                    )
                ],
                open_questions=[],
                follow_up_queries=[],
            )

    store.claim(run.run_id)
    run_research(store, run, Sources(), Models())
    result = store.get(run.run_id).model_dump(mode="json")
    assert result["status"] == "completed"
    assert fetched == ([DIRECTORY] if mode == "urls" else [BIO])
    assert searched == ([] if mode == "urls" else ["Jane Smith Example official biography"])
    assert result["result"]["research_progress"]["new_findings"] == 1
    assert result["result"]["findings"][0]["quote"] == QUOTE
    assert result["result"]["accepted_facts"] == []
    assert len(fetched) <= run.request.max_documents
    assert discovery_leads(store, run, context) == (
        [{"url": DIRECTORY, "label": "Supplied source"}]
        if mode == "urls"
        else [
            {"url": BIO, "label": "Jane Smith biography"},
            {"url": DIRECTORY, "label": "Prior citation"},
        ]
    )


def test_repeated_quote_does_not_become_a_new_database_proposal(tmp_path: Path) -> None:
    store, run, _ = setup_gap(tmp_path, "urls")

    class Sources:
        def search(self, query: str, limit: int = 10) -> list[str]:
            raise AssertionError("URL only")

        def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
            return dict(
                url=DIRECTORY,
                text="Jane Smith President",
                document=dict(
                    document_version_id="d2",
                    content_digest="sha256:abc",
                    published_at=None,
                    fetched_at=world_clock["as_of"],
                ),
            )

    class Models:
        usage: list[dict[str, Any]] = []

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            if schema is ResearchGapPlan:
                return {"queries": [], "source_urls": [DIRECTORY]}
            return dict(
                answer="Rephrased unsupported answer",
                findings=[
                    dict(
                        statement="A rephrased assertion",
                        quote="Jane Smith President",
                        url=DIRECTORY,
                        named_parties=["Jane Smith"],
                    )
                ],
                open_questions=[],
                follow_up_queries=[],
            )

    store.claim(run.run_id)
    run_research(store, run, Sources(), Models())
    result = store.get(run.run_id).model_dump(mode="json")
    assert result["status"] == "partial"
    assert result["result"]["findings"] == []
    assert result["result"]["research_progress"]["status"] == "no_new_evidence"
    assert result["result"]["research_progress"]["unchanged_findings"] == 1
    assert "unchanged" in result["result"]["answer"]
    proposal = json.loads((store.directory(run.run_id) / "proposal.json").read_text())
    assert proposal["findings"] == []


def test_multiple_retries_keep_gap_context_but_a_new_question_does_not(tmp_path: Path) -> None:
    store, run, context = setup_gap(tmp_path)
    for i in range(3):
        run = store.submit(
            run.request.model_copy(
                update={"idempotency_key": f"retry-{i}", "parent_run_id": run.run_id}
            )
        )
        assert follow_up_context(store, run) == context
    changed = store.submit(
        run.request.model_copy(
            update={
                "idempotency_key": "other",
                "parent_run_id": run.run_id,
                "question": "Who owns Another Company?",
            }
        )
    )
    assert follow_up_context(store, changed) is None


def test_retry_keeps_useful_sources_discovered_by_an_earlier_attempt(tmp_path: Path) -> None:
    store, run, context = setup_gap(tmp_path)
    learned = "https://publisher.example/complete-biography"
    (store.directory(run.run_id) / "document-1.json").write_text(
        json.dumps(
            {
                "url": learned,
                "text": QUOTE,
                "raw_text": QUOTE,
                "document": {"document_version_id": "new-capture"},
            }
        )
    )
    store.finish(
        run.run_id,
        "partial",
        result={"findings": [{"url": learned, "quote": QUOTE, "statement": QUOTE}]},
    )
    retry = store.submit(
        run.request.model_copy(
            update={"idempotency_key": "retry-leads", "parent_run_id": run.run_id}
        )
    )
    assert learned in {lead["url"] for lead in discovery_leads(store, retry, context)}
    restricted = retry.model_copy(
        update={
            "request": retry.request.model_copy(update={"source_mode": "urls", "urls": [DIRECTORY]})
        }
    )
    assert discovery_leads(store, restricted, context) == [
        {"url": DIRECTORY, "label": "Supplied source"}
    ]
