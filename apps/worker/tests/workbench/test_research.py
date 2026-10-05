from pathlib import Path
from typing import Any

import pytest
from nodetrust_contracts import ResearchRunRequest
from nodetrust_orchestration import RunStore
from nodetrust_sources.web import SourceFetchError
from nodetrust_worker.workbench import run_research


def request(**changes: object) -> ResearchRunRequest:
    return ResearchRunRequest.model_validate(
        dict(
            question="Who owns Example?",
            source_mode="urls",
            urls=["https://example.com/report"],
            strategy="focused",
            model_id="one",
            judge_model_id="two",
            output_mode="preview",
            max_seconds=300,
            max_documents=20,
            max_cost_usd=None,
            parent_run_id=None,
            conversation_id=None,
            idempotency_key="a",
            **changes,
        )
    )


class Sources:
    def search(self, query: str, limit: int = 10) -> list[str]:
        raise AssertionError("URL-only run must never search")

    def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
        return {
            "url": request["url"],
            "text": "Example owns Sample.",
            "document": {
                "document_version_id": "document-1",
                "content_digest": "sha256:abc",
                "published_at": None,
                "fetched_at": world_clock["as_of"],
            },
        }


class Models:
    usage: list[dict[str, Any]] = []

    def complete(
        self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
    ) -> dict[str, Any]:
        return {
            "answer": "Example owns Sample.",
            "findings": [
                {
                    "statement": "Example owns Sample",
                    "url": "https://example.com/report",
                    "quote": "Example owns Sample.",
                },
                {"statement": "Invented", "url": "https://evil.example", "quote": "Invented"},
            ],
            "open_questions": [],
            "follow_up_queries": [],
        }


def test_preview_retains_evidence_and_rejects_invented_quotes(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    assert store.claim(run.run_id)
    run_research(store, run, Sources(), Models())
    result = store.get(run.run_id).model_dump(mode="json")
    assert result["status"] == "completed"
    assert len(result["result"]["findings"]) == 1
    assert result["result"]["accepted_facts"] == []
    assert any(event["kind"] == "finding_rejected" for event in store.events(run.run_id))


def test_idempotency_and_reconnect_sequence(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    assert store.submit(request()).run_id == run.run_id
    store.event(run.run_id, "researcher", "fetch", "fetch")
    assert [event["sequence"] for event in store.events(run.run_id, after=2)] == [3]
    with pytest.raises(ValueError, match="different request"):
        store.submit(request().model_copy(update={"question": "Different"}))


def test_cancelled_queued_run_never_claimed(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    assert store.cancel(run.run_id).status == "cancelled"
    assert not store.claim(run.run_id)


def test_recovery_does_not_duplicate_running_effects(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    assert store.recover_interrupted() == 1
    assert store.get(run.run_id).status == "partial"
    assert not store.claim(run.run_id)


def test_restart_reconciles_only_the_matching_committer_receipt(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request().model_copy(update={"output_mode": "ingest"}))
    store.claim(run.run_id)
    result = {"claimset_id": "c1", "ingestion_config_hash": "frozen-config"}
    store.finish(run.run_id, "running", result=result)
    store.recover_interrupted()
    receipt = {**result, "run_id": run.run_id, "accepted_facts": ["f1"]}
    assert not store.reconcile_ingestion(run.run_id, {**receipt, "claimset_id": "other"})
    assert store.reconcile_ingestion(run.run_id, receipt)
    assert not store.reconcile_ingestion(run.run_id, receipt)
    assert store.get(run.run_id).status == "completed"


def test_research_and_evaluations_share_a_durable_spending_cap(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    store.reserve_cost(run.run_id, 0.6, 1.0)
    restarted = RunStore(tmp_path)
    with pytest.raises(ValueError, match="spending cap"):
        restarted.reserve_cost(run.run_id, 0.5, 1.0)
    restarted.reserve_cost(run.run_id, 0.4, 1.0)


def test_layout_whitespace_is_resolved_to_an_exact_retained_quote(tmp_path: Path) -> None:
    class WrappedSources(Sources):
        def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
            value: Any = super().fetch(request, world_clock)
            value["text"] = "Example\nowns\u00a0Sample."
            return value

    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    run_research(store, run, WrappedSources(), Models())
    report = store.get(run.run_id).model_dump(mode="json")["result"]
    assert report["findings"][0]["quote"] == "Example\nowns\u00a0Sample."
    assert len(report["findings"]) == 1


def test_missing_citations_get_one_bounded_repair_attempt(tmp_path: Path) -> None:
    class RepairModels(Models):
        calls = 0

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            self.calls += 1
            response = super().complete(model_id, role, prompt, schema, timeout)
            if self.calls == 1:
                response["findings"][0]["quote"] = "Example probably owns Sample"
            else:
                assert "no verifiable citations" in prompt
            return response

    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    models = RepairModels()
    run_research(store, run, Sources(), models)
    assert models.calls == 2
    assert store.get(run.run_id).status == "completed"
    assert (store.directory(run.run_id) / "extraction-0-0.json").exists()
    assert any(e["kind"] == "citation_repair" for e in store.events(run.run_id))


def test_uncited_answer_stays_partial_and_cannot_be_proposed_as_a_fact(tmp_path: Path) -> None:
    from nodetrust_orchestration.knowledge import KnowledgeSteward

    class UncitedModels(Models):
        calls = 0

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            self.calls += 1
            return {
                "answer": "An unsupported answer",
                "findings": [],
                "open_questions": [],
                "follow_up_queries": [],
            }

    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    models = UncitedModels()
    run_research(store, run, Sources(), models)
    result = store.get(run.run_id)
    assert result.status == "partial"
    assert models.calls == 2
    assert result.model_dump(mode="json")["result"]["open_questions"]
    proposal = KnowledgeSteward(store).get(run.run_id, ingestion_ready=True)
    assert proposal.findings == []
    assert any("No supported findings" in item for item in proposal.blockers)


@pytest.mark.parametrize(
    "quote", ["Example may own Sample.", "Example owns Other.", "Example … Sample."]
)
def test_quote_matching_never_fuzzily_changes_words_or_omissions(quote: str) -> None:
    from nodetrust_orchestration.knowledge import retained_quote

    assert retained_quote("Example owns Sample.", quote) is None


class BlockingWeb:
    """A web where one register answers every page with a bot challenge."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.fetched: list[str] = []

    def search(self, query: str, limit: int = 10) -> list[str]:
        self.queries.append(query)
        if query == "Who owns Example?":
            return ["https://news.example/owner", "https://registry.example/entry"]
        return [f"https://www.register.example/page-{index}" for index in range(limit)]

    def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
        url = str(request["url"])
        self.fetched.append(url)
        if "register.example" in url:
            raise SourceFetchError("http_error", "Source returned HTTP 202")
        return Sources().fetch(request, world_clock)


def test_a_refusing_site_cannot_consume_the_document_budget(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(
        request().model_copy(
            update={
                "source_mode": "web",
                "urls": [],
                "max_documents": 6,
                "research_focus": ["sanctions"],
            }
        )
    )
    assert store.claim(run.run_id)
    web = BlockingWeb()
    run_research(store, run, web, Models())

    # The plain question is searched before register-specific queries.
    assert web.queries[0] == "Who owns Example?"
    # The refusing register is tried once, then skipped; ordinary sources are still fetched.
    assert sum("register.example" in url for url in web.fetched) == 1
    assert {"https://news.example/owner", "https://registry.example/entry"} <= set(web.fetched)
    events = store.events(run.run_id)
    assert any(
        event["kind"] == "source_skipped" and event["data"]["host"] == "register.example"
        for event in events
    )


def test_one_site_is_capped_at_three_documents(tmp_path: Path) -> None:
    class OneSite(BlockingWeb):
        def search(self, query: str, limit: int = 10) -> list[str]:
            return [f"https://one.example/page-{index}" for index in range(limit)]

    store = RunStore(tmp_path)
    run = store.submit(
        request().model_copy(update={"source_mode": "web", "urls": [], "max_documents": 8})
    )
    assert store.claim(run.run_id)
    web = OneSite()
    run_research(store, run, web, Models())
    assert len(web.fetched) == 3


class PlanningModels(Models):
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(
        self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
    ) -> dict[str, Any]:
        self.prompts.append(prompt)
        if "short web search queries" in prompt:
            return {"queries": ["Zara owner", "Inditex subsidiaries"], "source_urls": []}
        return super().complete(model_id, role, prompt, schema, timeout)


def test_a_long_question_is_searched_as_short_planned_queries(tmp_path: Path) -> None:
    question = (
        "Which company is Zara, the Spanish clothing brand? Who owns it, and what connections "
        "does it have with subsidiaries and suppliers?"
    )
    store = RunStore(tmp_path)
    run = store.submit(
        request().model_copy(update={"source_mode": "web", "urls": [], "question": question})
    )
    assert store.claim(run.run_id)
    web = BlockingWeb()
    run_research(store, run, web, PlanningModels())
    assert web.queries[:2] == ["Zara owner", "Inditex subsidiaries"]
    assert question not in web.queries


def test_a_search_outage_is_stated_on_the_run(tmp_path: Path) -> None:
    class Outage(BlockingWeb):
        def search(self, query: str, limit: int = 10) -> list[str]:
            raise SourceFetchError("search_unavailable", "Web search is unavailable: CAPTCHA.")

    store = RunStore(tmp_path)
    run = store.submit(request().model_copy(update={"source_mode": "web", "urls": []}))
    assert store.claim(run.run_id)
    run_research(store, run, Outage(), Models())
    finished = store.get(run.run_id)
    assert finished.status == "partial"
    assert finished.error == "Web search is unavailable: CAPTCHA."


def test_subscription_discovery_builds_a_valid_web_search_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib

    import nodetrust_models.workbench as model_module
    from nodetrust_models import ResearchModels, SubscriptionCLITransport
    from nodetrust_worker.workbench import subscription_discovery

    built: list[Any] = []
    real = SubscriptionCLITransport

    class Recording(real):  # type: ignore[misc,valid-type]
        def __init__(self, **options: Any) -> None:
            super().__init__(**options)  # validates the runtime binding exactly as in production
            built.append(options["binding"])

        def complete(self, **_: Any) -> dict[str, Any]:
            return {"output": {"queries": [], "source_urls": ["https://a.example/"]}, "usage": {}}

    monkeypatch.setattr(model_module, "SubscriptionCLITransport", Recording)
    catalog = {
        "claude": {"provider": "anthropic", "model": "claude-x", "version": "1", "kind": "claude_cli",
                   "executable": "/usr/bin/true", "paid": False},
    }
    discover = subscription_discovery(
        ResearchModels(catalog, hashlib.sha256(b"workbench-discovery").hexdigest(), None), catalog
    )
    assert discover is not None
    assert discover("BBVA CEO", 5) == ["https://a.example/"]
    [binding] = built
    assert binding["role"] == "discovery"
    assert binding["transport"]["tool_policy"] == "web_search_only"


def test_discovery_needs_a_subscription_claude_cli() -> None:
    from nodetrust_models import ResearchModels
    from nodetrust_worker.workbench import subscription_discovery

    codex_only = {"codex": {"provider": "openai", "model": "m", "version": "1", "kind": "codex_cli",
                            "executable": "/usr/bin/true", "paid": False}}
    assert subscription_discovery(ResearchModels(codex_only, "0" * 64, None), codex_only) is None


def test_local_company_brain_disables_claude_research_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The local UI flow uses Codex research and reserves Claude only for judging."""
    from nodetrust_models import ResearchModels
    from nodetrust_worker.workbench import subscription_discovery

    monkeypatch.setenv("NODETRUST_DISABLE_CLAUDE_DISCOVERY", "1")
    catalog = {"claude": {"provider": "anthropic", "model": "claude-x", "version": "1",
                           "kind": "claude_cli", "executable": "/usr/bin/true", "paid": False}}
    assert subscription_discovery(ResearchModels(catalog, "0" * 64, None), catalog) is None


def test_a_follow_up_task_skips_pages_already_read_and_knows_what_is_established(
    tmp_path: Path,
) -> None:
    class Recording(Models):
        def __init__(self) -> None:
            self.prompts: list[str] = []

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            self.prompts.append(prompt)
            return super().complete(model_id, role, prompt, schema, timeout)

    store = RunStore(tmp_path)
    run = store.submit(
        request().model_copy(
            update={"urls": ["https://example.com/old", "https://example.com/report"]}
        ),
        execution_config={
            "brain_follow_up": {
                "known": [{"statement": "Example is headquartered in Madrid", "url": "https://example.com/old"}],
                "read_urls": ["https://example.com/old"],
            }
        },
    )
    assert store.claim(run.run_id)
    web = BlockingWeb()
    models = Recording()
    run_research(store, run, web, models)

    assert web.fetched == ["https://example.com/report"]
    assert any(event["kind"] == "already_read" for event in store.events(run.run_id))
    extraction = models.prompts[-1]
    assert "already_established_not_evidence" in extraction
    assert "Example is headquartered in Madrid" in extraction


def test_malformed_model_output_is_retried_once_with_the_same_model(tmp_path: Path) -> None:
    from nodetrust_models.recordings import ModelTransportFailure

    class FlakyOnce(Models):
        def __init__(self) -> None:
            self.calls = 0

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            self.calls += 1
            if self.calls == 1:
                raise ModelTransportFailure("malformed", "subscription CLI returned malformed structured output")
            return super().complete(model_id, role, prompt, schema, timeout)

    store = RunStore(tmp_path)
    run = store.submit(request())
    assert store.claim(run.run_id)
    run_research(store, run, Sources(), FlakyOnce())
    assert store.get(run.run_id).status == "completed"
    assert any(event["kind"] == "retry" for event in store.events(run.run_id))


def test_an_evidence_refresh_keeps_earlier_findings_without_asking_the_extractor(
    tmp_path: Path,
) -> None:
    class NoModel(Models):
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            raise AssertionError("A re-read must not extract again")

    urls = [f"https://example.com/page-{index}" for index in range(4)]
    store = RunStore(tmp_path)
    run = store.submit(
        request().model_copy(update={"urls": urls}),
        execution_config={
            "evidence_refresh": {
                "answer": "Example owns Sample.",
                "findings": [
                    {"statement": "Example owns Sample", "url": urls[3], "quote": "Example owns Sample."},
                    {"statement": "Gone", "url": urls[0], "quote": "No longer on the page."},
                ],
                "open_questions": ["Since when?"],
            }
        },
    )
    assert store.claim(run.run_id)
    run_research(store, run, Sources(), NoModel())

    result = store.get(run.run_id).model_dump(mode="json")["result"]
    # All four pages of one site are re-read: the per-site cap applies to search results only.
    assert result["documents_count"] == 4
    assert [finding["statement"] for finding in result["findings"]] == ["Example owns Sample"]
    assert result["open_questions"][0] == "Since when?"
    assert "1 earlier findings were no longer on the re-read pages" in result["open_questions"]


@pytest.mark.parametrize(
    ("kind", "advice"),
    [("unauthenticated", "codex login"), ("quota", "usage limit")],
)
def test_login_and_quota_failures_tell_the_analyst_what_to_do(kind: str, advice: str) -> None:
    from nodetrust_models.recordings import ModelTransportFailure
    from nodetrust_worker.workbench import _extract_with_one_retry, _failure_reason

    calls: list[int] = []

    def fail() -> dict[str, Any]:
        calls.append(1)
        raise ModelTransportFailure(kind, "subscription CLI failure")  # type: ignore[arg-type]

    with pytest.raises(ModelTransportFailure) as raised:
        _extract_with_one_retry(fail, lambda *_: None)
    assert calls == [1]  # logging in again or waiting is needed; retrying cannot help
    assert advice in _failure_reason(raised.value)
