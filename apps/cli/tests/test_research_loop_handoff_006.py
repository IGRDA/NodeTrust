"""BEH-046 handoff proof for the deterministic 005 research loop.

This is deliberately not the later live-model/process-boundary acceptance test. It proves the
inherited 005 claim honestly: a name reaches the commit doors, becomes searchable, and retains
claim/decision/run lineage while recording that no model or entailment judge ran.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from nodetrust_cli.research_loop import adapters
from nodetrust_cli.research_loop import run as research_run

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "experiments/configs/m1-synthetic.json"
CONFIG_HASH = "76728333ccdb78cb3acd7389605a41094238ac709e7a203f35a2217bc504fa54"
FIXTURE = ROOT / "packages/sources/fixtures/corpus/gleif/records/former-name.json"
LEI = "HWUPKR0MPOU8FGXBT394"
LEGAL_NAME = "Apple Inc."


@dataclass
class _RecordingDatabase:
    """Record calls made through the two security-definer doors and the outbox read."""

    claimset_batches: list[dict[str, Any]] = field(default_factory=list)
    alias_batches: list[list[dict[str, Any]]] = field(default_factory=list)
    selected_roles: list[str] = field(default_factory=list)

    def connect(self, database_url: str) -> _Connection:
        assert database_url == "postgresql://committer-only/unused"
        return _Connection(self)


class _Result:
    def __init__(self, row: tuple[object, ...] | None = None) -> None:
        self._row = row

    def fetchone(self) -> tuple[object, ...] | None:
        return self._row


class _Connection:
    def __init__(self, database: _RecordingDatabase) -> None:
        self._database = database

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *args: object) -> None:
        del args

    def execute(
        self,
        query: str,
        parameters: tuple[object, ...] | None = None,
    ) -> _Result:
        normalized = " ".join(query.split())
        if normalized == "SET ROLE nodetrust_committer":
            self._database.selected_roles.append("nodetrust_committer")
            return _Result()
        if "public.commit_claimset" in normalized:
            assert parameters is not None
            batch = cast(dict[str, Any], getattr(parameters[0], "obj"))
            self._database.claimset_batches.append(batch)
            fact_ids = [row["fact_id"] for row in batch["fact_projections"]]
            return _Result(({"status": "committed", "fact_ids": fact_ids},))
        if "public.commit_aliases" in normalized:
            assert parameters is not None
            aliases = cast(list[dict[str, Any]], getattr(parameters[0], "obj"))
            self._database.alias_batches.append(aliases)
            return _Result(({"status": "committed"},))
        if normalized == "SELECT count(*) FROM public.outbox_events":
            event_count = sum(
                len(batch["fact_projections"]) for batch in self._database.claimset_batches
            )
            return _Result((event_count,))
        raise AssertionError(f"unexpected database operation: {normalized}")

    def commit(self) -> None:
        return None


def test_name_in_becomes_searchable_provenance_bearing_facts_without_a_model(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """005 handoff: deterministic structured data is useful without overstating T2."""

    cache_root = tmp_path / "source-recordings"
    cache_root.mkdir()
    (cache_root / f"gleif.{LEI}.json").write_bytes(FIXTURE.read_bytes())

    database = _RecordingDatabase()
    monkeypatch.setattr(cast(Any, adapters).psycopg, "connect", database.connect)
    monkeypatch.setattr(research_run, "resolve_name", lambda name: (LEI, LEGAL_NAME))

    outcome = research_run.research_name(
        LEGAL_NAME,
        database_url="postgresql://committer-only/unused",
        repository_root=tmp_path,
        run_config_path=CONFIG,
        config_hash=CONFIG_HASH,
        cache_root=cache_root,
    )

    assert outcome.outcome == "committed"
    assert outcome.fact_ids
    assert outcome.failure_codes == ()
    assert outcome.telemetry["model_calls"] == 0

    assert len(database.claimset_batches) == 1
    batch = database.claimset_batches[0]
    payload = cast(dict[str, Any], batch["signed_claimset"]["payload"])
    claims = cast(list[dict[str, Any]], payload["claims"])
    decisions = cast(list[dict[str, Any]], batch["decision_events"])
    facts = cast(list[dict[str, Any]], batch["fact_projections"])
    run = cast(dict[str, Any], batch["run_state"])

    assert {fact["fact_id"] for fact in facts} == set(outcome.fact_ids)
    claims_by_id = {claim["claim_id"]: claim for claim in claims}
    decisions_by_fact = {
        fact_id: decision
        for decision in decisions
        for fact_id in decision["accepted_fact_refs"]
    }
    for fact in facts:
        decision = decisions_by_fact[fact["fact_id"]]
        claim = claims_by_id[decision["claim_id"]]
        assert fact["run_id"] == decision["run_id"] == claim["run_id"] == outcome.run_id
        assert decision["decision_id"]
        assert claim["claim_id"]
        assert decision["judge_provider"] is None
        assert claim["extractor_provider"] == "deterministic"

    aliases = [alias for alias_batch in database.alias_batches for alias in alias_batch]
    subject_ids = {fact["subject_id"] for fact in facts}
    searchable_names = {
        alias["text"].casefold()
        for alias in aliases
        if alias["entity_id"] in subject_ids and alias["evidence_id"]
    }
    assert LEGAL_NAME.casefold() in searchable_names

    assert run["run_id"] == outcome.run_id
    assert run["recording_sets"]["model"]["recording_count"] == 0
    assert run["telemetry"]["provider_request_ids"] == []
    assert run["telemetry"]["measured_cost_usd"] == 0.0
    assert database.selected_roles == ["nodetrust_committer", "nodetrust_committer"]
