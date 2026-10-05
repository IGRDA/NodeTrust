from nodetrust_evals.workbench import (
    QUESTION_CLASSES,
    generate_cases,
    inverse_cases,
    retrieval_score,
)


def test_synthetic_generation_is_reproducible_and_family_split() -> None:
    cases = generate_cases(42, 10)
    assert cases == generate_cases(42, 10)
    assert {case["class"] for case in cases} == set(QUESTION_CLASSES)
    for family in range(10):
        assert len({case["split"] for case in cases if case["family"] == family}) == 1


def test_production_seed_is_not_correctness_ground_truth() -> None:
    cases = inverse_cases(
        [
            {
                "subject": "A",
                "predicate": "owns",
                "object": "B",
                "source_digest": "abc",
                "evidence_id": "e1",
                "quote": "A owns B",
            }
        ],
        provenance="production",
    )
    assert cases[0]["metric_scope"] == "retrieval_fidelity"


def test_retrieval_penalizes_missing_and_irrelevant_evidence() -> None:
    assert retrieval_score(["a", "b"], ["a", "c"]) == {"precision": 0.5, "recall": 0.5}


def test_process_evaluator_rejects_a_quote_absent_from_retained_text() -> None:
    from nodetrust_evals.workbench import evaluate_run

    run = {
        "run_id": "example",
        "config_hash": "a" * 64,
        "status": "completed",
        "request": {
            "max_documents": 2,
            "source_mode": "urls",
            "urls": ["https://example.org"],
            "output_mode": "preview",
        },
        "result": {"findings": [{"url": "https://example.org", "quote": "Invented ownership"}]},
    }
    events = [{"sequence": 1, "kind": "document", "data": {"url": "https://example.org"}}]
    result = evaluate_run(
        run,
        events,
        suite="research",
        retained_text={"https://example.org": "No ownership disclosure."},
    )
    assert result["checks"]["findings_have_retained_sources"]
    assert not result["checks"]["findings_have_exact_retained_quotes"]
    assert not result["passed"]


def test_brain_cannot_pass_as_completed_without_resolved_successful_research() -> None:
    from nodetrust_evals.workbench import evaluate_run

    run = {
        "run_id": "brain",
        "config_hash": "a" * 64,
        "status": "completed",
        "request": {
            "workflow": "brain",
            "max_documents": 2,
            "source_mode": "web",
            "urls": [],
            "output_mode": "preview",
            "max_tasks": 1,
        },
        "result": {"plan": {"tasks": [{"question": "Ownership"}]}},
    }
    events = [
        {"sequence": 1, "kind": "instruction", "data": {}},
        {"sequence": 2, "kind": "delegation", "data": {"child_run_id": "missing"}},
        {"sequence": 3, "kind": "completed", "data": {}},
    ]
    score = evaluate_run(run, events, suite="brain")
    assert not score["passed"]
    assert not score["checks"]["delegation_links_resolve"]
    assert not score["checks"]["completion_has_successful_tasks"]
    assert not evaluate_run(run, events, suite="research")["checks"]["suite_matches_workflow"]
