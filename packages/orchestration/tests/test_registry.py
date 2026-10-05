"""Official-register companies and evidenced trade names reach the database only via the Committer."""

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from nodetrust_contracts import ResearchRunRequest
from nodetrust_orchestration import RunStore
from nodetrust_orchestration.knowledge import KnowledgeSteward
from nodetrust_orchestration.registry import (
    command_status,
    process_registry_commands,
    queue_companies,
    queue_trade_name,
)
from nodetrust_sources.gleif_seed import record_url

FIXTURE = Path(__file__).parents[2] / "sources/fixtures/corpus/gleif/records/former-name.json"
LEI = "HWUPKR0MPOU8FGXBT394"
ENTITY = "0b8ececd-5397-5cbf-a8d0-d9969bda7da7"
PAGE = "https://www.owner.example/brands"
RAW = "<html><body><p>Owner Group runs the <b>Zara</b> and Massimo Dutti brands.</p></body></html>"
TEXT = "Owner Group runs the Zara and Massimo Dutti brands."


class Port:
    def __init__(self) -> None:
        self.gleif: list[Any] = []
        self.batches: list[Any] = []

    def commit_gleif_seed(self, records: object) -> object:
        self.gleif.append(records)
        return {"status": "committed", "new_entities": 1, "new_facts": 0}

    def commit_corpus_batch(self, batch: object) -> object:
        self.batches.append(batch)
        return {"status": "committed", "new_aliases": 1}


def fixture_fetch(recorded: dict[str, tuple[str, bytes]]) -> Callable[[str, str], bytes]:
    def fetch(name: str, url: str) -> bytes:
        assert url == record_url(LEI)
        payload = FIXTURE.read_bytes()
        recorded[name] = (url, payload)
        return payload

    return fetch


def allow(_: list[Mapping[str, Any]]) -> None:
    return None


def request(**changes: object) -> ResearchRunRequest:
    return ResearchRunRequest.model_validate(
        {
            "question": "Who owns Zara?",
            "source_mode": "web",
            "urls": [],
            "strategy": "deep",
            "model_id": "one",
            "judge_model_id": "two",
            "output_mode": "preview",
            "max_seconds": 1200,
            "max_documents": 80,
            "max_cost_usd": None,
            "parent_run_id": None,
            "conversation_id": None,
            "idempotency_key": "a",
            **changes,
        }
    )


def retained_run(tmp_path: Path, *, preview_only: bool = False) -> tuple[RunStore, str]:
    store = RunStore(tmp_path / "workbench")
    run = store.submit(request())
    (store.directory(run.run_id) / "document-1.json").write_text(
        json.dumps(
            {
                "url": PAGE,
                "text": TEXT,
                "raw_text": RAW,
                "preview_only": preview_only,
                "source": {
                    "source_id": "0f575ee8-1577-45be-a79d-45cf706f5c1d",
                    "source_key": "custom-web-0f575ee8",
                    "independence": {"independence_group": "publisher:www.owner.example"},
                },
                "document": {
                    "document_id": "65c97a64-7ce0-552c-82d7-1f5212ab96c9",
                    "document_version_id": "12ea3eac-5320-5a54-b6f0-74e5b0ba90c7",
                    "content_digest": "sha256:" + "a" * 64,
                    "blob_ref": "blob:sha256:" + "a" * 64,
                    "fetched_at": "2026-09-25T13:30:48+00:00",
                },
            }
        )
    )
    return store, run.run_id


def test_the_committer_rebuilds_register_records_from_the_retrieved_documents(
    tmp_path: Path,
) -> None:
    commands, receipts = tmp_path / "commands", tmp_path / "receipts"
    queued = queue_companies(commands, [LEI.lower()], include_children=False, fetch_factory=fixture_fetch)
    assert command_status(receipts, commands, queued["command_id"])["status"] == "queued"

    port = Port()
    process_registry_commands(commands, receipts, RunStore(tmp_path / "wb"), port, allow)

    [records] = port.gleif
    assert [record["lei"] for record in records] == [LEI]
    assert records[0]["content"] == FIXTURE.read_text()
    assert command_status(receipts, commands, queued["command_id"])["status"] == "committed"
    # A command is committed once; a restart does not repeat it.
    process_registry_commands(commands, receipts, RunStore(tmp_path / "wb"), port, allow)
    assert len(port.gleif) == 1


def test_register_documents_from_anywhere_but_gleif_are_refused(tmp_path: Path) -> None:
    commands, receipts = tmp_path / "commands", tmp_path / "receipts"
    queued = queue_companies(commands, [LEI], include_children=False, fetch_factory=fixture_fetch)
    path = commands / "registry" / f"{queued['command_id']}.json"
    command = json.loads(path.read_text())
    for item in command["documents"].values():
        item["url"] = "https://evil.example/lei-records/" + LEI
    path.write_text(json.dumps(command))

    port = Port()
    process_registry_commands(commands, receipts, RunStore(tmp_path / "wb"), port, allow)
    assert port.gleif == []
    status = command_status(receipts, commands, queued["command_id"])
    assert status["status"] == "failed"
    assert "api.gleif.org" in status["error"]


def test_a_trade_name_commits_the_exact_quoted_span_and_the_alias(tmp_path: Path) -> None:
    store, run_id = retained_run(tmp_path)
    commands, receipts = tmp_path / "commands", tmp_path / "receipts"
    queued = queue_trade_name(
        commands, store, run_id=run_id, url=PAGE, quote=TEXT, entity_id=ENTITY, text="Zara",
        require_current=allow,
    )
    port = Port()
    process_registry_commands(commands, receipts, store, port, allow)

    [batch] = port.batches
    [evidence] = batch["evidence"]
    assert RAW[evidence["start"] : evidence["end"]] == evidence["quoted_text"]
    assert "Zara" in evidence["quoted_text"]
    [alias] = batch["aliases"]
    assert alias == {
        **alias,
        "entity_id": ENTITY,
        "text": "Zara",
        "alias_type": "trade_name",
        "evidence_id": evidence["evidence_id"],
    }
    assert batch.get("facts") is None and batch.get("entities") is None
    assert command_status(receipts, commands, queued["command_id"])["status"] == "committed"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"text": "Zar"}, "must contain"),
        ({"quote": "Owner Group owns Zara."}, "not on the retained page"),
        ({"url": "https://other.example/"}, "not retained"),
    ],
)
def test_a_trade_name_needs_its_own_evidence(
    tmp_path: Path, changes: dict[str, str], message: str
) -> None:
    store, run_id = retained_run(tmp_path)
    arguments = {"url": PAGE, "quote": TEXT, "text": "Zara", **changes}
    with pytest.raises(ValueError, match=message):
        queue_trade_name(
            tmp_path / "commands", store, run_id=run_id, entity_id=ENTITY,
            require_current=allow, **arguments,
        )


def test_a_previewed_page_cannot_evidence_a_trade_name(tmp_path: Path) -> None:
    store, run_id = retained_run(tmp_path, preview_only=True)
    with pytest.raises(ValueError, match="Approve this website"):
        queue_trade_name(
            tmp_path / "commands", store, run_id=run_id, url=PAGE, quote=TEXT,
            entity_id=ENTITY, text="Zara", require_current=allow,
        )


def test_refreshing_evidence_rereads_only_the_pages_already_found(tmp_path: Path) -> None:
    store, run_id = retained_run(tmp_path)
    store.claim(run_id)
    store.finish(run_id, "partial")

    child = KnowledgeSteward(store).refresh_evidence(run_id, "revision-2")

    assert child.request.source_mode == "urls"
    assert child.request.urls == [PAGE]
    assert child.request.max_documents == 1
    assert child.request.parent_run_id == run_id


def test_refreshing_evidence_carries_the_findings_to_the_re_read(tmp_path: Path) -> None:
    store, run_id = retained_run(tmp_path)
    store.claim(run_id)
    finding = {"statement": "Zara is a brand of Inditex", "url": PAGE, "quote": TEXT}
    store.finish(run_id, "partial", result={"answer": "Yes.", "findings": [finding], "open_questions": []})

    child = KnowledgeSteward(store).refresh_evidence(run_id, "revision-2")

    assert child.execution_config is not None
    carried = child.execution_config.model_dump(mode="json")["evidence_refresh"]
    assert carried["findings"] == [finding]
