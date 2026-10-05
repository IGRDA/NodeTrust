"""T482 acceptance contract for semantic PATH traversal over completed Postgres facts."""

from __future__ import annotations

import copy
import hashlib
import importlib
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_INTEGRATION_TESTS = _REPOSITORY_ROOT / "packages" / "storage" / "tests" / "integration"
_API_TESTS = Path(__file__).resolve().parent


def _fixture_modules() -> tuple[Any, Any, Any]:
    """Load only the official commit/completion and configured-API test fixtures."""

    for test_root in (_INTEGRATION_TESTS, _API_TESTS):
        if str(test_root) not in sys.path:
            sys.path.insert(0, str(test_root))
    return (
        importlib.import_module("test_m1_read_models"),
        importlib.import_module("test_completed_run_citation_projection"),
        importlib.import_module("test_m6_configured_acceptance"),
    )


def _semantic_digest(read_fixture: Any, subject_id: UUID, object_id: UUID) -> str:
    return hashlib.sha256(
        read_fixture._canonical(
            {
                "subject_id": str(subject_id),
                "predicate": "OWNS",
                "object_id": str(object_id),
                "valid_from": _stored_valid_from(read_fixture),
            }
        )
    ).hexdigest()


def _stored_valid_from(read_fixture: Any) -> str:
    value = read_fixture.VALID_FROM
    assert hasattr(value, "isoformat"), "the committed fixture must provide a valid-from instant"
    return cast(str, value.isoformat())


def _api_valid_from(read_fixture: Any) -> str:
    stored = _stored_valid_from(read_fixture)
    if "T" not in stored:
        return f"{stored}T00:00:00Z"
    return stored.replace("+00:00", "Z")


def _append_accepted_hop(
    batch: dict[str, Any],
    *,
    read_fixture: Any,
    claim_id: UUID,
    decision_id: UUID,
    fact_id: UUID,
    subject_id: UUID,
    object_id: UUID,
    evidence_id: UUID,
    percentage: float,
) -> None:
    signed = cast(dict[str, Any], batch["signed_claimset"])
    payload = cast(dict[str, Any], signed["payload"])
    original_claim = cast(list[dict[str, Any]], payload["claims"])[0]
    original_decision = cast(list[dict[str, Any]], batch["decision_events"])[0]
    original_fact = cast(list[dict[str, Any]], batch["fact_projections"])[0]

    claim = copy.deepcopy(original_claim)
    claim["claim_id"] = str(claim_id)
    claim["subject_ref"] = {"kind": "resolved", "entity_id": str(subject_id)}
    claim["object_ref"] = {"kind": "resolved", "entity_id": str(object_id)}
    claim["evidence_ids"] = [str(evidence_id)]
    claim["qualifiers"] = {"percentage": percentage, "percentage_unknown_reason": None}
    claim["semantic_digest"] = _semantic_digest(read_fixture, subject_id, object_id)
    cast(list[dict[str, Any]], payload["claims"]).append(claim)

    decision = copy.deepcopy(original_decision)
    decision["decision_id"] = str(decision_id)
    decision["claim_id"] = str(claim_id)
    decision["accepted_fact_refs"] = [str(fact_id)]
    decision["evidence_assessment"]["evidence_refs"] = [str(evidence_id)]
    cast(list[dict[str, Any]], batch["decision_events"]).append(decision)

    fact = copy.deepcopy(original_fact)
    fact["fact_id"] = str(fact_id)
    fact["subject_id"] = str(subject_id)
    fact["object_id"] = str(object_id)
    fact["evidence_ids"] = [str(evidence_id)]
    fact["qualifiers"] = {"percentage": percentage, "percentage_unknown_reason": None}
    cast(list[dict[str, Any]], batch["fact_projections"]).append(fact)


def _refresh_closed_artifacts(batch: dict[str, Any], *, read_fixture: Any) -> None:
    """Keep the official signed batch internally consistent after adding retained facts."""

    signed = cast(dict[str, Any], batch["signed_claimset"])
    payload = cast(dict[str, Any], signed["payload"])
    protected = cast(dict[str, Any], signed["envelope"])["protected"]
    payload_bytes = read_fixture._canonical(payload)
    payload_digest = hashlib.sha256(payload_bytes).hexdigest()
    protected["payload_digest"] = f"sha256:{payload_digest}"
    protected["payload_size"] = len(payload_bytes)

    claims = cast(list[dict[str, Any]], payload["claims"])
    semantic_artifact = {
        "accepted": [
            claim["semantic_digest"] for claim in claims if claim["predicate"] == "OWNS"
        ],
        "rejected": [
            claim["semantic_digest"] for claim in claims if claim["predicate"] != "OWNS"
        ],
    }
    semantic_bytes = read_fixture._canonical(semantic_artifact)
    semantic_digest = hashlib.sha256(semantic_bytes).hexdigest()
    protected["semantic_digest"] = semantic_digest

    run_state = cast(dict[str, Any], batch["run_state"])
    run_state["semantic_projection"]["semantic_digest"] = semantic_digest
    for artifact in cast(list[dict[str, Any]], run_state["artifacts"]):
        if artifact["artifact_type"] == "claimset":
            artifact["digest"] = payload_digest
            artifact["size_bytes"] = len(payload_bytes)
        elif artifact["artifact_type"] == "semantic_artifact":
            artifact["digest"] = semantic_digest
            artifact["size_bytes"] = len(semantic_bytes)


def _retained_path_batch(read_fixture: Any) -> tuple[dict[str, Any], dict[str, UUID]]:
    """Create a completed-only corpus through the same commit shape used in production."""

    batch = copy.deepcopy(cast(dict[str, Any], read_fixture._commit_batch()))
    facts = {
        "first": read_fixture.FACT_ID,
        "second": uuid5(NAMESPACE_URL, "T482 ownership hop two"),
        "cycle": uuid5(NAMESPACE_URL, "T482 ownership cycle"),
        "disconnected": uuid5(NAMESPACE_URL, "T482 disconnected ownership"),
    }
    entities = {
        "source": read_fixture.SUBJECT_ID,
        "middle": read_fixture.OBJECT_ID,
        "target": uuid5(NAMESPACE_URL, "T482 path target"),
        "disconnected_source": uuid5(NAMESPACE_URL, "T482 disconnected source"),
        "disconnected_target": uuid5(NAMESPACE_URL, "T482 disconnected target"),
        "unresolved": uuid5(NAMESPACE_URL, "T482 unresolved identity"),
    }

    first_claim = cast(list[dict[str, Any]], batch["signed_claimset"]["payload"]["claims"])[0]
    first_fact = cast(list[dict[str, Any]], batch["fact_projections"])[0]
    first_claim["qualifiers"] = {"percentage": 80.0, "percentage_unknown_reason": None}
    first_claim["semantic_digest"] = _semantic_digest(
        read_fixture, entities["source"], entities["middle"]
    )
    first_fact["qualifiers"] = {"percentage": 80.0, "percentage_unknown_reason": None}

    _append_accepted_hop(
        batch,
        read_fixture=read_fixture,
        claim_id=uuid5(NAMESPACE_URL, "T482 ownership claim two"),
        decision_id=uuid5(NAMESPACE_URL, "T482 ownership decision two"),
        fact_id=facts["second"],
        subject_id=entities["middle"],
        object_id=entities["target"],
        evidence_id=read_fixture.REJECTED_EVIDENCE_ID,
        percentage=60.0,
    )
    _append_accepted_hop(
        batch,
        read_fixture=read_fixture,
        claim_id=uuid5(NAMESPACE_URL, "T482 ownership cycle claim"),
        decision_id=uuid5(NAMESPACE_URL, "T482 ownership cycle decision"),
        fact_id=facts["cycle"],
        subject_id=entities["target"],
        object_id=entities["source"],
        evidence_id=read_fixture.ACCEPTED_EVIDENCE_ID,
        percentage=100.0,
    )
    _append_accepted_hop(
        batch,
        read_fixture=read_fixture,
        claim_id=uuid5(NAMESPACE_URL, "T482 disconnected ownership claim"),
        decision_id=uuid5(NAMESPACE_URL, "T482 disconnected ownership decision"),
        fact_id=facts["disconnected"],
        subject_id=entities["disconnected_source"],
        object_id=entities["disconnected_target"],
        evidence_id=read_fixture.REJECTED_EVIDENCE_ID,
        percentage=100.0,
    )
    _refresh_closed_artifacts(batch, read_fixture=read_fixture)
    return batch, {**facts, **entities}


@contextmanager
def _completed_multihop_scenario() -> Iterator[tuple[str, dict[str, UUID]]]:
    read_fixture, completed_fixture, _api_fixture = _fixture_modules()
    surface = completed_fixture._basic_surface()
    batch, identifiers = _retained_path_batch(read_fixture)
    with read_fixture._isolated_database(surface) as database_url:
        with read_fixture._role_connection(database_url, "nodetrust_committer") as connection:
            receipt = surface.commit_claimset(connection, batch)
            connection.commit()
        assert receipt["status"] == "committed"
        checkpoint = completed_fixture._recovery_checkpoint(
            batch["run_state"],
            completed_fixture._outbox_high_water(surface, database_url),
        )
        completed_fixture._complete(database_url, checkpoint)
        yield database_url, identifiers


def _path_request(source_id: UUID, target_id: UUID) -> dict[str, str]:
    return {
        "document_type": "PATH_REQUEST",
        "schema_version": "1.0.0",
        "source_entity_ref": str(source_id),
        "target_entity_ref": str(target_id),
        "as_of": "2026-07-08T09:30:00Z",
        "temporal_view": "world",
    }


def _chain_ids(value: object) -> set[str]:
    if isinstance(value, Mapping):
        own = {
            item
            for key, item in value.items()
            if key == "citation_chain_id" and isinstance(item, str)
        }
        return own.union(*(_chain_ids(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_chain_ids(item) for item in value)) if value else set()
    return set()


def _assert_nonfabricated_indeterminate(payload: Mapping[str, object], reason: str) -> None:
    assert payload["ordered_hops"] == []
    assert payload["weakest_hop"] is None
    assert payload["exposure_derivation"] == {
        "lower": 0.0,
        "upper": 1.0,
        "status": "indeterminate",
        "contributing_hop_refs": [],
        "reason": reason,
    }


def test_configured_path_preserves_completed_multihop_ranges_and_refuses_fabrication() -> None:
    with _completed_multihop_scenario() as (database_url, ids):
        read_fixture, _completed_fixture, api_fixture = _fixture_modules()
        valid_from = _api_valid_from(read_fixture)
        client, read_port = api_fixture._configured_client(database_url)
        first_chain = read_port.get_citation_chain(ids["first"], version_no=1)
        second_chain = read_port.get_citation_chain(ids["second"], version_no=1)
        assert first_chain is not None and second_chain is not None
        first_chain_id = api_fixture._chain_id(first_chain)
        second_chain_id = api_fixture._chain_id(second_chain)

        determinate = client.post(
            "/paths", json=_path_request(ids["source"], ids["target"])
        )
        cycle = client.post(
            "/paths", json=_path_request(ids["source"], ids["disconnected_source"])
        )
        unresolved = client.post(
            "/paths", json=_path_request(ids["source"], ids["unresolved"])
        )

    assert determinate.status_code == 200, determinate.text
    path = determinate.json()
    assert path["document_type"] == "PATH_RESULT"
    assert path["outcome"] == "determinate"
    assert [hop["predicate"] for hop in path["ordered_hops"]] == ["OWNS", "OWNS"]
    assert [hop["valid_from"] for hop in path["ordered_hops"]] == [valid_from, valid_from]
    assert [hop["valid_to"] for hop in path["ordered_hops"]] == [None, None]
    assert [_chain_ids(hop) for hop in path["ordered_hops"]] == [
        {str(first_chain_id)},
        {str(second_chain_id)},
    ]
    assert path["weakest_hop"] == 1
    assert path["exposure_derivation"] == {
        "lower": 0.48,
        "upper": 0.48,
        "status": "determinate",
        "contributing_hop_refs": [0, 1],
        "reason": None,
    }

    assert cycle.status_code == 200, cycle.text
    cycle_path = cycle.json()
    assert cycle_path["outcome"] == "cycle_detected"
    _assert_nonfabricated_indeterminate(cycle_path, "cycle_detected")

    assert unresolved.status_code == 200, unresolved.text
    unresolved_path = unresolved.json()
    assert unresolved_path["outcome"] == "ambiguous"
    _assert_nonfabricated_indeterminate(unresolved_path, "unresolved_identity")
