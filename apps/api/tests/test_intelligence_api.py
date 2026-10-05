from datetime import datetime
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
from nodetrust_api.routes.intelligence import create_intelligence_router
from nodetrust_contracts import CountryRiskPolicy, EntityIntelligence


class Port:
    def policy(self, revision: int | None = None) -> CountryRiskPolicy:
        if revision and revision != 1:
            raise LookupError("Country policy revision not found")
        return CountryRiskPolicy.model_validate({"revision": 1, "ratings": []})

    def update_policy(self, policy: CountryRiskPolicy) -> CountryRiskPolicy:
        raise ValueError("Country policy changed; reload before saving")

    def entity(
        self,
        entity_ref: UUID,
        *,
        world_as_of: datetime,
        belief_as_of: datetime,
        policy_revision: int | None = None,
    ) -> EntityIntelligence:
        assert world_as_of.year == 2025 and belief_as_of.year == 2026
        return EntityIntelligence.model_validate(
            {
                "entity_ref": str(entity_ref),
                "policy_revision": policy_revision or 1,
                "signals": [],
                "path_depth": 2,
                "coverage_notice": "Incomplete coverage",
            }
        )


def test_policy_contract_and_conflict_are_visible() -> None:
    app = FastAPI()
    app.router.routes.extend(create_intelligence_router(Port()).routes)
    client = TestClient(app)
    assert client.get("/country-risk-policy").json()["revision"] == 1
    assert client.get("/country-risk-policy?revision=2").status_code == 404
    assert (
        client.put("/country-risk-policy", json={"revision": 1, "ratings": []}).status_code == 409
    )
    assert (
        client.put(
            "/country-risk-policy",
            json={
                "revision": 1,
                "ratings": [{"country_code": "china", "level": "red", "reason": "policy"}],
            },
        ).status_code
        == 422
    )


def test_intelligence_requires_both_clocks_and_retains_policy_revision() -> None:
    app = FastAPI()
    app.router.routes.extend(create_intelligence_router(Port()).routes)
    client = TestClient(app)
    endpoint = "/entities/00000000-0000-4000-8000-000000000001/intelligence"
    assert client.get(endpoint).status_code == 422
    response = client.get(
        endpoint,
        params={
            "world_as_of": "2025-01-01T00:00:00Z",
            "belief_as_of": "2026-01-01T00:00:00Z",
            "policy_revision": 1,
        },
    )
    assert response.status_code == 200
    assert response.json()["signals"] == []
    assert response.json()["policy_revision"] == 1
