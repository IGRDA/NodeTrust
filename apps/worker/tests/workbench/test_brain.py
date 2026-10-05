import json
from pathlib import Path
from typing import Any

import pytest
from nodetrust_contracts import ResearchRunRequest
from nodetrust_orchestration import RunStore
from nodetrust_worker.workbench_brain import run_brain


def request(**changes: Any) -> ResearchRunRequest:
    return ResearchRunRequest.model_validate(
        {
            "question": "Investigate Example ownership and leadership",
            "workflow": "brain",
            "coordinator_model_id": "planner",
            "source_mode": "urls",
            "urls": ["https://example.com/report"],
            "strategy": "focused",
            "model_id": "research",
            "judge_model_id": "judge",
            "output_mode": "preview",
            "max_seconds": 300,
            "max_documents": 2,
            "max_cost_usd": 1,
            "parent_run_id": None,
            "conversation_id": "conversation",
            "idempotency_key": "brain",
            **changes,
        }
    )


class Sources:
    def search(self, query: str, limit: int = 10) -> list[str]:
        raise AssertionError("URL-only research cannot search")

    def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
        return {
            "url": request["url"],
            "text": "PRIVATE SOURCE EVIDENCE",
            "document": {
                "document_version_id": "d1",
                "content_digest": "sha256:test",
                "fetched_at": world_clock["as_of"],
            },
        }


class Models:
    def __init__(self) -> None:
        self.usage: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []

    def complete(
        self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
    ) -> dict[str, Any]:
        self.calls.append((role, prompt))
        if role == "planner":
            assert "PRIVATE SOURCE EVIDENCE" not in prompt
            assert model_id == "planner"
            return {
                "summary": "Research ownership and leadership separately.",
                "tasks": [
                    {"question": "Who owns Example?", "purpose": "Identify ownership"},
                    {"question": "Who leads Example?", "purpose": "Identify leadership"},
                ],
            }
        assert role == "extractor"
        return {
            "answer": "A supported report",
            "findings": [
                {
                    "statement": "Source evidence",
                    "quote": "PRIVATE SOURCE EVIDENCE",
                    "url": "https://example.com/report",
                }
            ],
            "open_questions": [],
            "follow_up_queries": [],
        }


def test_brain_delegates_linked_runs_and_returns_reports_without_planner_evidence(
    tmp_path: Path,
) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    models = Models()
    run_brain(store, run, Sources(), models)
    completed = store.get(run.run_id)
    assert completed.status == "completed"
    result = completed.model_dump(mode="json")["result"]
    assert len(result["child_run_ids"]) == 2
    children = [store.get(identifier) for identifier in result["child_run_ids"]]
    assert all(
        child.request.workflow == "research" and child.request.parent_run_id == run.run_id
        for child in children
    )
    assert all(child.request.conversation_id == "conversation" for child in children)
    assert sum(child.request.max_documents for child in children) == 2
    assert all(child.request.max_seconds <= 300 for child in children)
    assert all(child.status == "completed" for child in children)
    assert [role for role, _ in models.calls] == ["planner", "extractor", "extractor"]
    events = store.events(run.run_id)
    assert len([e for e in events if e["kind"] == "delegation"]) == 2
    assert len([e for e in events if e["kind"] == "task_result"]) == 2
    assert "PRIVATE SOURCE EVIDENCE" not in str(events)
    store.reserve_cost(children[0].run_id, 0.6, 100)
    with pytest.raises(ValueError, match="spending cap"):
        store.reserve_cost(children[1].run_id, 0.5, 100)


def test_cancel_during_research_stops_child_and_prevents_next_delegation(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)

    class CancellingSources(Sources):
        def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
            store.cancel(run.run_id)
            return super().fetch(request, world_clock)

    models = Models()
    run_brain(store, run, CancellingSources(), models)
    assert store.get(run.run_id).status == "cancelled"
    children = [child for child in store.recent() if child.request.parent_run_id == run.run_id]
    assert len(children) == 1 and children[0].status == "cancelled"
    assert [role for role, _ in models.calls] == ["planner"]


def test_invalid_plan_cannot_exceed_task_limit(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request(max_tasks=1))
    store.claim(run.run_id)
    run_brain(store, run, Sources(), Models())
    assert store.get(run.run_id).status == "failed"
    assert len(store.recent()) == 1


def test_failed_research_makes_brain_partial_and_retains_child(tmp_path: Path) -> None:
    class FailedSources(Sources):
        def fetch(self, request: dict[str, object], world_clock: dict[str, object]) -> object:
            raise ValueError("Source unavailable")

    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    run_brain(store, run, FailedSources(), Models())
    finished = store.get(run.run_id)
    assert finished.status == "partial"
    assert len(finished.model_dump(mode="json")["result"]["child_run_ids"]) == 2


def test_followup_planner_receives_only_prior_objective_and_status(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    parent = store.submit(request())
    store.finish(parent.run_id, "completed", result={"answer": "PRIVATE SOURCE EVIDENCE"})
    run = store.submit(request(parent_run_id=parent.run_id, idempotency_key="followup"))
    store.claim(run.run_id)
    run_brain(store, run, Sources(), Models())
    assert store.get(run.run_id).status == "completed"


class BlockedSearch(Sources):
    def __init__(self) -> None:
        self.searches = 0

    def search(self, query: str, limit: int = 10) -> list[str]:
        from nodetrust_sources.web import SourceFetchError

        self.searches += 1
        raise SourceFetchError("search_unavailable", "Web search is unavailable: CAPTCHA.")


def test_a_search_outage_stops_the_investigation_and_says_why(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run = store.submit(request(source_mode="web", urls=[], max_documents=4))
    store.claim(run.run_id)
    sources = BlockedSearch()
    run_brain(store, run, sources, Models())

    finished = store.get(run.run_id)
    result = finished.model_dump(mode="json")["result"]
    # The second task would have hit the same outage, so it is never launched.
    assert len(result["child_run_ids"]) == 1
    assert finished.status == "partial"
    assert result["summary"].startswith("Stopped: Web search is unavailable: CAPTCHA.")
    assert [row["state"] for row in result["coverage"]] == ["not_found", "not_started"]
    assert result["coverage"][0]["reason"] == "Web search is unavailable: CAPTCHA."


def test_blind_spots_are_listed_and_a_follow_up_plans_only_for_them(tmp_path: Path) -> None:
    class HalfAnswered(Models):
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            # Tasks run in plan order; every extraction after the first task finds nothing.
            if role == "extractor" and sum(call[0] == "extractor" for call in self.calls) >= 1:
                self.calls.append((role, prompt))
                return {"answer": "", "findings": [], "open_questions": [], "follow_up_queries": []}
            return super().complete(model_id, role, prompt, schema, timeout)

    store = RunStore(tmp_path)
    run = store.submit(request(max_documents=4))
    store.claim(run.run_id)
    run_brain(store, run, Sources(), HalfAnswered())

    first = store.get(run.run_id)
    coverage = first.model_dump(mode="json")["result"]["coverage"]
    assert [(row["purpose"], row["state"]) for row in coverage] == [
        ("Identify ownership", "answered"),
        ("Identify leadership", "not_found"),
    ]
    summary = first.model_dump(mode="json")["result"]["summary"]
    assert summary.startswith("2 parts: 1 answered, 1 not found. Not found: Identify leadership")

    follow_up = store.submit(
        request(parent_run_id=run.run_id, idempotency_key="follow-up", question="Continue")
    )
    store.claim(follow_up.run_id)
    models = Models()
    run_brain(store, follow_up, Sources(), models)
    planner_prompt = next(prompt for role, prompt in models.calls if role == "planner")
    payload = json.loads(planner_prompt[planner_prompt.index("{"):])
    # The coordinator is told what is open, and never the evidence behind what is answered.
    assert payload["previous_turn"]["open_parts"] == [
        {"part": "Identify leadership", "state": "not_found", "open_questions": ["Who leads Example?"]}
    ]
    assert payload["previous_turn"]["answered_parts"] == ["Identify ownership"]
    assert "PRIVATE SOURCE EVIDENCE" not in planner_prompt
    assert "Source evidence" not in planner_prompt

    # Its research tasks build on the earlier turn instead of starting over.
    children = [store.get(i) for i in store.get(follow_up.run_id).model_dump(mode="json")["result"]["child_run_ids"]]
    earlier = children[0].model_dump(mode="json")["execution_config"]["brain_follow_up"]
    assert earlier["known"] == [{"statement": "Source evidence", "url": "https://example.com/report"}]
    assert earlier["read_urls"] == ["https://example.com/report"]


@pytest.mark.parametrize(
    ("question", "focus", "kept"),
    [
        ("What is BBVA's country of incorporation?", [], True),
        ("Coverage gaps remain for EU, US, UK and UN official lists.", [], False),
        ("Coverage gaps remain for EU, US, UK and UN official lists.", ["sanctions"], True),
        ("No complete evidence-backed answer was produced", ["sanctions"], False),
        ("The answer has no verified source quotes.", [], False),
        # Already answered; only a second source is asked for.
        ("Independently corroborate Telefónica's CEO and chair through its annual report.", [], False),
        ("Shareholder stakes cannot be corroborated from regulatory filings.", [], False),
        ("2 earlier findings were no longer on the re-read pages", [], False),
    ],
)
def test_only_researchable_open_questions_keep_a_part_open(
    question: str, focus: list[str], kept: bool
) -> None:
    from nodetrust_worker.workbench_brain import _substantive

    assert _substantive(question, focus) is kept


@pytest.mark.parametrize(
    "first_failure",
    [
        "transport",  # the subscription CLI returned malformed structured output
        "schema",  # the CLI answered, but the plan misses the plan schema
    ],
)
def test_a_malformed_coordinator_plan_is_retried_once(tmp_path: Path, first_failure: str) -> None:
    # Regression (2026-09-26): an El Corte Inglés investigation failed in 40 s on one bad plan.
    from nodetrust_models.recordings import ModelTransportFailure

    class FlakyPlanner(Models):
        planned = 0

        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            if role == "planner":
                self.planned += 1
                if self.planned == 1:
                    if first_failure == "transport":
                        raise ModelTransportFailure("malformed", "subscription CLI returned malformed structured output")
                    return {"summary": "no tasks key"}
            return super().complete(model_id, role, prompt, schema, timeout)

    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    models = FlakyPlanner()
    run_brain(store, run, Sources(), models)
    assert models.planned == 2
    assert store.get(run.run_id).status == "completed"
    assert any(event["kind"] == "retry" for event in store.events(run.run_id))


def test_a_coordinator_that_keeps_failing_says_why(tmp_path: Path) -> None:
    from nodetrust_models.recordings import ModelTransportFailure

    class Broken(Models):
        def complete(
            self, model_id: str, role: str, prompt: str, schema: type[object], timeout: int = 180
        ) -> dict[str, Any]:
            raise ModelTransportFailure("quota", "subscription usage limit reached")

    store = RunStore(tmp_path)
    run = store.submit(request())
    store.claim(run.run_id)
    run_brain(store, run, Sources(), Broken())
    failed = store.get(run.run_id)
    assert failed.status == "failed"
    assert failed.error is not None and "quota" in failed.error and "usage limit" in failed.error
