import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from nodetrust_api.routes.workbench import create_workbench_router
from nodetrust_orchestration import RunStore


def payload() -> dict[str, Any]:
    return dict(
        question="Who owns Example?",
        source_mode="urls",
        urls=["https://example.com"],
        strategy="focused",
        model_id="codex",
        judge_model_id="claude",
        output_mode="preview",
        max_seconds=300,
        max_documents=20,
        max_cost_usd=None,
        parent_run_id=None,
        conversation_id=None,
        idempotency_key="request-1",
    )


def client(root: Path) -> TestClient:
    app = FastAPI()
    app.include_router(create_workbench_router(root))
    return TestClient(app)


def test_submission_cancel_and_resumable_stream(tmp_path: Path) -> None:
    api = client(tmp_path)
    first = api.post("/workbench/runs", json=payload())
    assert first.status_code == 202
    run_id = first.json()["run_id"]
    assert api.post("/workbench/runs", json=payload()).json()["run_id"] == run_id
    assert api.post(f"/workbench/runs/{run_id}/cancel").json()["status"] == "cancelled"
    events = api.get(f"/workbench/runs/{run_id}/events").json()
    stream = api.get(f"/workbench/runs/{run_id}/stream", headers={"Last-Event-ID": "2"})
    assert "id: 1\n" not in stream.text and "id: 2\n" not in stream.text
    assert "id: 3\n" in stream.text and "event: done" in stream.text
    assert [event["sequence"] for event in events] == [1, 2, 3]


def test_independent_judge_and_unconfigured_ingestion_are_required(tmp_path: Path) -> None:
    api = client(tmp_path)
    assert (
        api.post("/workbench/runs", json={**payload(), "judge_model_id": "codex"}).status_code
        == 422
    )
    assert (
        api.post("/workbench/runs", json={**payload(), "output_mode": "ingest"}).status_code == 422
    )
    assert (
        api.post(
            "/workbench/query", json={"query": "SELECT 1", "language": "sql", "limit": 1}
        ).status_code
        == 503
    )


def test_evaluations_are_persisted_and_tagged(tmp_path: Path) -> None:
    api = client(tmp_path)
    run_id = api.post("/workbench/runs", json=payload()).json()["run_id"]
    api.post(f"/workbench/runs/{run_id}/cancel")
    result = api.post(
        "/workbench/evaluations", json={"run_ids": [run_id], "suite": "brain", "judge": False}
    )
    assert result.status_code == 200
    score = result.json()["results"][0]
    assert score["tier"] == "T0" and score["quadrant"] == "①"
    assert api.get("/workbench/evaluations").json()["results"][0]["run_id"] == run_id
    assert RunStore(tmp_path).get(run_id).status == "cancelled"


def test_brain_requires_and_freezes_coordinator_assignment(tmp_path: Path) -> None:
    api = client(tmp_path)
    body = {**payload(), "workflow": "brain"}
    assert api.post("/workbench/runs", json=body).status_code == 422
    assert (
        api.post("/workbench/runs", json={**body, "coordinator_model_id": "missing"}).status_code
        == 422
    )
    response = api.post("/workbench/runs", json={**body, "coordinator_model_id": "codex"})
    assert response.status_code == 202
    run = response.json()
    assert run["request"]["workflow"] == "brain"
    assert "codex" in run["execution_config"]["models"]
    assert (
        api.post(
            "/workbench/runs", json={**body, "coordinator_model_id": "codex", "max_tasks": 4}
        ).status_code
        == 422
    )


def test_missing_proposal_is_an_empty_state_not_a_polling_error(tmp_path: Path) -> None:
    api = client(tmp_path)
    run_id = api.post("/workbench/runs", json=payload()).json()["run_id"]
    response = api.get(f"/workbench/runs/{run_id}/proposal")
    assert response.status_code == 200
    assert response.json() is None
    response = api.post(
        f"/workbench/runs/{run_id}/proposal", json={"proposal_hash": "0" * 64, "action": "approve"}
    )
    assert response.status_code == 404


def test_missing_information_followup_route_keeps_research_preview_only(tmp_path: Path) -> None:
    from nodetrust_orchestration import atomic_json
    from nodetrust_orchestration.knowledge import KnowledgeSteward

    api = client(tmp_path)
    run_id = api.post("/workbench/runs", json=payload()).json()["run_id"]
    store = RunStore(tmp_path)
    store.finish(run_id, "completed", result={"answer": "Unresolved address"})
    steward = KnowledgeSteward(store)
    steward.propose(run_id, {"findings": []}, {})
    path = f"/workbench/runs/{run_id}/research-missing-information"
    assert api.post(path, json={}).status_code == 409
    child = store.submit(
        store.get(run_id).request.model_copy(
            update={"idempotency_key": "ingestion-child", "output_mode": "ingest"}
        )
    )
    store.finish(
        child.run_id,
        "running",
        result={"claimset_id": "claimset", "ingestion_config_hash": "config"},
    )
    proposal_path = store.directory(run_id) / "proposal.json"
    proposal = json.loads(proposal_path.read_text())
    proposal["ingestion_run_id"] = child.run_id
    atomic_json(proposal_path, proposal)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    atomic_json(
        receipts / (child.run_id + ".json"),
        {
            "run_id": child.run_id,
            "claimset_id": "claimset",
            "ingestion_config_hash": "config",
            "batch_hash": "f" * 64,
            "status": "prepared",
            "expires_at": "2099-01-01T00:00:00Z",
            "changes": [],
            "decisions": [
                {"disposition": "abstain", "reason_codes": ["entity_resolution_required"]}
            ],
            "follow_up_count": 0,
            "graph_status": "not_applicable",
        },
    )
    response = api.post(path, json={})
    assert response.status_code == 202, response.text
    assert response.json()["request"]["output_mode"] == "preview"
    assert response.json()["request"]["parent_run_id"] == run_id
    assert api.post(path, json={}).json()["run_id"] == response.json()["run_id"]
    assert (
        api.post("/workbench/runs/not-a-run/research-missing-information", json={}).status_code
        == 404
    )


def test_source_approval_refresh_and_revocation_api(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("NODETRUST_SOURCE_APPROVALS", str(tmp_path / "policies.json"))
    monkeypatch.setattr("nodetrust_sources.web.check_robots", lambda url: None)
    api = client(tmp_path)
    body = {
        "domain": "publisher.example",
        "terms_url": "https://publisher.example/terms",
        "permission_basis": "Written permission",
        "reviewer": "Operator",
        "publisher_domain": "publisher.example",
        "original_publication_confirmed": True,
        "predicates": ["OFFICER_OF"],
        "retention": "project_lifetime",
        "confirmed": True,
        "expires_at": None,
    }
    builtin = api.get("/workbench/sources").json()
    assert any(row["origin"] == "built_in" for row in builtin)
    assert api.post("/workbench/sources", json={**body, "confirmed": False}).status_code == 422
    result = api.post("/workbench/sources", json=body)
    assert result.status_code == 201, result.text
    entry = result.json()
    assert entry["origin"] == "custom"
    assert api.post("/workbench/sources", json={**body, "domain": "www.sec.gov"}).status_code == 409
    run = api.post("/workbench/runs", json=payload()).json()
    root = RunStore(tmp_path)
    assert api.post(f"/workbench/runs/{run['run_id']}/refresh-evidence", json={}).status_code == 409
    root.finish(run["run_id"], "completed", result={"answer": "Old preview"})
    path = f"/workbench/runs/{run['run_id']}/refresh-evidence"
    refreshed = api.post(path, json={})
    assert refreshed.status_code == 202, refreshed.text
    assert refreshed.json()["request"]["output_mode"] == "preview"
    assert refreshed.json()["request"]["parent_run_id"] == run["run_id"]
    assert api.post(path, json={}).json()["run_id"] == refreshed.json()["run_id"]
    assert root.get(run["run_id"]).config_hash == run["config_hash"]
    revoked = api.post(
        f"/workbench/sources/{entry['policy_id']}/revoke",
        json={"reviewer": "Operator", "reason": "Permission withdrawn"},
    )
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    assert api.get("/workbench/sources").json()[-1]["revocation_reason"] == "Permission withdrawn"
    assert api.post(path, json={}).json()["run_id"] != refreshed.json()["run_id"]
