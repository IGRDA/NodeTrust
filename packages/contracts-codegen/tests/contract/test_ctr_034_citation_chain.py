"""CTR-034 contract tests for a complete, auditable citation traversal."""

from __future__ import annotations

import copy
import importlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol, cast

import pytest

JsonObject = dict[str, object]

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
SCHEMA_PATH = REPOSITORY_ROOT / "contracts" / "schema" / "citation_chain.schema.json"
SCHEMA_ID = "https://nodetrust.local/schema/citation_chain.schema.json"

CHAIN_ID = "10000000-0000-4000-8000-000000000034"
ASSERTION_ID = "20000000-0000-4000-8000-000000000034"
FACT_ID = "30000000-0000-4000-8000-000000000034"
DECISION_ID = "40000000-0000-4000-8000-000000000034"
CLAIM_ID = "50000000-0000-4000-8000-000000000034"
EVIDENCE_ID = "60000000-0000-4000-8000-000000000034"
DOCUMENT_VERSION_ID = "70000000-0000-4000-8000-000000000034"
SOURCE_ID = "80000000-0000-4000-8000-000000000034"
RUN_ID = "90000000-0000-4000-8000-000000000034"

RUNTIME_CONSTRAINTS: dict[str, JsonObject] = {
    "complete-citation-closure": {
        "id": "complete-citation-closure",
        "enforced_by": "accepted-knowledge-query",
        "operation": "exact-referential-closure",
        "path": [
            "assertion.fact",
            "fact.decision",
            "decision.claim",
            "claim.evidence_spans",
            "evidence_spans.document_versions",
            "document_versions.sources",
            "fact|decision|claim.run",
        ],
        "reject_orphans": True,
        "reject_missing": True,
    },
    "accepted-evidence-path": {
        "id": "accepted-evidence-path",
        "enforced_by": "accepted-knowledge-query",
        "operation": "require-accepted-entailed-recoverable-path",
        "decision_disposition": "/decision/disposition",
        "required_disposition": "accept",
        "fact_evidence_ids": "/fact/evidence_ids",
        "entailment": "/evidence_spans/*/verdict",
        "required_entailment": "entailed",
        "source_use": "/sources/*/producer_use",
        "required_source_use": "evidence",
        "run_state": "/run/state",
        "required_run_state": "completed",
    },
    "exact-evidence-slice": {
        "id": "exact-evidence-slice",
        "enforced_by": "accepted-knowledge-query",
        "operation": "retained-document-slice-equals",
        "document_key": "/evidence_spans/*/document_version_id",
        "start": "/evidence_spans/*/start_offset",
        "end": "/evidence_spans/*/end_offset",
        "quoted_text": "/evidence_spans/*/quoted_text",
        "coordinate_system": "unicode_code_point",
        "interval": "half_open",
    },
    "statement-from-accepted-fact": {
        "id": "statement-from-accepted-fact",
        "enforced_by": "accepted-knowledge-query",
        "operation": "render-from-referenced-fact-version",
        "statement": "/assertion/text",
        "fact_id": "/assertion/fact_id",
        "fact_version": "/assertion/fact_version_no",
        "template": "/assertion/rendering",
        "forbid_source-narrative-as-fact": True,
    },
    "untrusted-content-isolation": {
        "id": "untrusted-content-isolation",
        "enforced_by": "api-cli-web-serializer",
        "operation": "display-only-content-fields",
        "untrusted_fields": [
            "/evidence_spans/*/quoted_text",
            "/sources/*/name",
        ],
        "forbidden_destinations": ["control", "instruction", "tool_input", "system_prompt"],
    },
}

_DELETE = object()


class _ValidationError(Protocol):
    @property
    def json_path(self) -> str: ...

    @property
    def message(self) -> str: ...


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> Iterable[_ValidationError]: ...


class _ValidatorClass(Protocol):
    def check_schema(self, schema: object) -> None: ...

    def __call__(self, schema: object, *, format_checker: object) -> _Validator: ...


class _FormatCheckerClass(Protocol):
    def __call__(self) -> object: ...


def _jsonschema_types() -> tuple[_ValidatorClass, _FormatCheckerClass]:
    module = importlib.import_module("jsonschema")
    validator_class = cast(_ValidatorClass, getattr(module, "Draft202012Validator"))
    format_checker_class = cast(_FormatCheckerClass, getattr(module, "FormatChecker"))
    return validator_class, format_checker_class


def _load_schema() -> JsonObject:
    assert SCHEMA_PATH.is_file(), (
        "CTR_034 requires contracts/schema/citation_chain.schema.json; "
        "T063 remains red until it exists"
    )
    decoded: object = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict), "CTR_034 schema root must be an object"
    return cast(JsonObject, decoded)


def _schema_errors(instance: object) -> list[str]:
    schema = _load_schema()
    validator_class, format_checker_class = _jsonschema_types()
    validator_class.check_schema(schema)
    validator = validator_class(schema, format_checker=format_checker_class())
    errors = sorted(validator.iter_errors(instance), key=lambda error: error.json_path)
    return [f"{error.json_path}: {error.message}" for error in errors]


def _assert_schema_valid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert not errors, "CTR_034 valid CitationChain rejected:\n" + "\n".join(errors)


def _assert_schema_invalid(instance: object) -> None:
    errors = _schema_errors(instance)
    assert errors, f"CTR_034 malformed CitationChain accepted: {instance!r}"


def _chain(*, quoted_text: str = "Acme owns 51% of Beta") -> JsonObject:
    return {
        "schema_version": "1.0.0",
        "citation_chain_id": CHAIN_ID,
        "chain_digest": "a" * 64,
        "as_of": "2025-01-15T23:59:59Z",
        "belief_as_of": "2025-01-16T10:00:00Z",
        "assertion": {
            "assertion_id": ASSERTION_ID,
            "text": "Acme owns 51% of Beta.",
            "rendering": "accepted-fact-template-v1",
            "fact_id": FACT_ID,
            "fact_version_no": 1,
        },
        "fact": {
            "fact_id": FACT_ID,
            "version_no": 1,
            "decision_id": DECISION_ID,
            "run_id": RUN_ID,
            "valid_from": "2025-01-15",
            "valid_to": None,
            "date_unknown_reason": None,
            "recorded_from": "2025-01-16T09:59:00Z",
            "recorded_to": None,
            "evidence_ids": [EVIDENCE_ID],
        },
        "decision": {
            "decision_id": DECISION_ID,
            "fact_id": FACT_ID,
            "fact_version_no": 1,
            "claim_id": CLAIM_ID,
            "run_id": RUN_ID,
            "decided_at": "2025-01-16T09:58:00Z",
            "disposition": "accept",
        },
        "claim": {
            "claim_id": CLAIM_ID,
            "run_id": RUN_ID,
            "semantic_digest": "b" * 64,
            "evidence_ids": [EVIDENCE_ID],
        },
        "evidence_spans": [
            {
                "evidence_id": EVIDENCE_ID,
                "document_version_id": DOCUMENT_VERSION_ID,
                "start_offset": 0,
                "end_offset": len(quoted_text),
                "offset_coordinate_system": "unicode_code_point",
                "offset_interval": "half_open",
                "quoted_text": quoted_text,
                "content_trust": "untrusted_source_text",
                "verdict": "entailed",
            }
        ],
        "document_versions": [
            {
                "document_version_id": DOCUMENT_VERSION_ID,
                "source_id": SOURCE_ID,
                "content_digest": f"sha256:{'c' * 64}",
                "blob_ref": f"blob:sha256:{'c' * 64}",
                "published_at": "2025-01-15T08:00:00Z",
                "published_at_unknown_reason": None,
                "fetched_at": "2025-01-15T09:00:00Z",
            }
        ],
        "sources": [
            {
                "source_id": SOURCE_ID,
                "source_key": "synthetic-registry",
                "source_version": 1,
                "name": "Synthetic Companies Registry",
                "producer_use": "evidence",
            }
        ],
        "run": {
            "run_id": RUN_ID,
            "config_hash": "d" * 64,
            "run_envelope_digest": f"sha256:{'e' * 64}",
            "world_clock_as_of": "2025-01-15T23:59:59Z",
            "state": "completed",
        },
    }


def _changed(document: JsonObject, path: tuple[str | int, ...], value: object) -> JsonObject:
    assert path
    result = copy.deepcopy(document)
    current: object = result
    for component in path[:-1]:
        if isinstance(component, int):
            assert isinstance(current, list)
            current = current[component]
        else:
            assert isinstance(current, dict)
            current = current[component]
    final = path[-1]
    if isinstance(final, int):
        assert isinstance(current, list)
        if value is _DELETE:
            current.pop(final)
        else:
            current[final] = value
    else:
        assert isinstance(current, dict)
        if value is _DELETE:
            current.pop(final, None)
        else:
            current[final] = value
    return result


def _constraint(schema: object, constraint_id: str) -> JsonObject | None:
    if not isinstance(schema, dict):
        return None
    candidates = schema.get("x-nodetrust-runtime-constraints")
    if not isinstance(candidates, list):
        return None
    matches = [
        cast(JsonObject, candidate)
        for candidate in candidates
        if isinstance(candidate, dict) and candidate.get("id") == constraint_id
    ]
    return matches[0] if len(matches) == 1 else None


def _objects_by_id(items: object, key: str, label: str) -> tuple[dict[str, JsonObject], list[str]]:
    if not isinstance(items, list) or not items:
        return {}, [f"{label}:not-nonempty-array"]
    result: dict[str, JsonObject] = {}
    for item in items:
        if not isinstance(item, dict):
            return {}, [f"{label}:item-not-object"]
        identity = item.get(key)
        if not isinstance(identity, str):
            return {}, [f"{label}:id-not-string"]
        if identity in result:
            return {}, [f"{label}:duplicate-id"]
        result[identity] = cast(JsonObject, item)
    return result, []


def _closure_errors(chain: object) -> list[str]:
    """Total oracle for joins and exact closure across authoritative records."""
    if not isinstance(chain, dict):
        return ["chain:not-object"]
    required_objects = ("assertion", "fact", "decision", "claim", "run")
    if any(not isinstance(chain.get(field), dict) for field in required_objects):
        return ["chain:missing-object-node"]
    assertion = cast(JsonObject, chain["assertion"])
    fact = cast(JsonObject, chain["fact"])
    decision = cast(JsonObject, chain["decision"])
    claim = cast(JsonObject, chain["claim"])
    run = cast(JsonObject, chain["run"])

    spans, errors = _objects_by_id(chain.get("evidence_spans"), "evidence_id", "spans")
    if errors:
        return errors
    documents, errors = _objects_by_id(
        chain.get("document_versions"), "document_version_id", "documents"
    )
    if errors:
        return errors
    sources, errors = _objects_by_id(chain.get("sources"), "source_id", "sources")
    if errors:
        return errors

    if (assertion.get("fact_id"), assertion.get("fact_version_no")) != (
        fact.get("fact_id"),
        fact.get("version_no"),
    ):
        return ["closure:assertion-fact"]
    if decision.get("fact_id") != fact.get("fact_id") or decision.get(
        "fact_version_no"
    ) != fact.get("version_no"):
        return ["closure:fact-decision"]
    if fact.get("decision_id") != decision.get("decision_id"):
        return ["closure:decision-id"]
    if decision.get("claim_id") != claim.get("claim_id"):
        return ["closure:decision-claim"]

    run_id = run.get("run_id")
    if any(node.get("run_id") != run_id for node in (fact, decision, claim)):
        return ["closure:run"]

    fact_evidence = fact.get("evidence_ids")
    claim_evidence = claim.get("evidence_ids")
    if (
        not isinstance(fact_evidence, list)
        or not isinstance(claim_evidence, list)
        or any(not isinstance(item, str) for item in (*fact_evidence, *claim_evidence))
    ):
        return ["closure:evidence-list"]
    referenced_span_ids = set(fact_evidence) | set(claim_evidence)
    if referenced_span_ids != set(spans):
        return ["closure:evidence"]
    if not any(spans[evidence_id].get("verdict") == "entailed" for evidence_id in fact_evidence):
        return ["closure:no-entailed-fact-evidence"]

    referenced_document_ids = [span.get("document_version_id") for span in spans.values()]
    if any(not isinstance(item, str) for item in referenced_document_ids):
        return ["closure:documents"]
    if set(referenced_document_ids) != set(documents):
        return ["closure:documents"]
    referenced_source_ids = [document.get("source_id") for document in documents.values()]
    if any(not isinstance(item, str) for item in referenced_source_ids):
        return ["closure:sources"]
    if set(referenced_source_ids) != set(sources):
        return ["closure:sources"]
    if decision.get("disposition") != "accept":
        return ["closure:not-accepted"]
    if any(source.get("producer_use") != "evidence" for source in sources.values()):
        return ["closure:ineligible-source"]
    if run.get("state") != "completed":
        return ["closure:run-not-completed"]
    return []


def _slice_errors(chain: object, document_text_by_id: object) -> list[str]:
    if not isinstance(chain, dict) or not isinstance(document_text_by_id, dict):
        return ["slice:malformed-input"]
    spans = chain.get("evidence_spans")
    if not isinstance(spans, list):
        return ["slice:spans-not-array"]
    for span in spans:
        if not isinstance(span, dict):
            return ["slice:span-not-object"]
        document_id = span.get("document_version_id")
        if not isinstance(document_id, str):
            return ["slice:document-id-invalid"]
        text = document_text_by_id.get(document_id)
        start = span.get("start_offset")
        end = span.get("end_offset")
        quote = span.get("quoted_text")
        if not isinstance(text, str):
            return ["slice:document-not-found"]
        if isinstance(start, bool) or not isinstance(start, int):
            return ["slice:start-not-integer"]
        if isinstance(end, bool) or not isinstance(end, int):
            return ["slice:end-not-integer"]
        if not isinstance(quote, str) or start < 0 or end <= start or end > len(text):
            return ["slice:invalid-range"]
        if text[start:end] != quote:
            return ["slice:quote-mismatch"]
    return []


requires_schema = pytest.mark.skipif(
    not SCHEMA_PATH.is_file(), reason="CTR_034 schema is intentionally absent during RED"
)


def test_CTR_034_closure_oracle_accepts_only_the_exact_complete_path() -> None:
    valid = _chain()
    assert _closure_errors(valid) == []
    assert _closure_errors(None) == ["chain:not-object"]
    assert _closure_errors({}) == ["chain:missing-object-node"]

    mutations = (
        (("assertion", "fact_id"), CLAIM_ID, "closure:assertion-fact"),
        (("decision", "fact_id"), CLAIM_ID, "closure:fact-decision"),
        (("fact", "decision_id"), CLAIM_ID, "closure:decision-id"),
        (("decision", "claim_id"), FACT_ID, "closure:decision-claim"),
        (("claim", "run_id"), CLAIM_ID, "closure:run"),
        (("fact", "evidence_ids"), [CLAIM_ID], "closure:evidence"),
        (("evidence_spans", 0, "verdict"), "not_entailed", "closure:no-entailed-fact-evidence"),
        (("evidence_spans", 0, "document_version_id"), CLAIM_ID, "closure:documents"),
        (("document_versions", 0, "source_id"), CLAIM_ID, "closure:sources"),
        (("decision", "disposition"), "abstain", "closure:not-accepted"),
        (("sources", 0, "producer_use"), "lead_only", "closure:ineligible-source"),
        (("run", "state"), "partial", "closure:run-not-completed"),
    )
    for path, value, expected in mutations:
        assert _closure_errors(_changed(valid, path, value)) == [expected]


def test_CTR_034_slice_oracle_uses_unicode_code_points_and_fails_closed() -> None:
    text = "😀Acme owns 51% of Beta."
    chain = _chain(quoted_text="Acme owns 51% of Beta")
    chain = _changed(chain, ("evidence_spans", 0, "start_offset"), 1)
    chain = _changed(chain, ("evidence_spans", 0, "end_offset"), 22)
    assert _slice_errors(chain, {DOCUMENT_VERSION_ID: text}) == []
    assert _slice_errors(None, {}) == ["slice:malformed-input"]
    assert _slice_errors(chain, {}) == ["slice:document-not-found"]
    assert _slice_errors(
        _changed(chain, ("evidence_spans", 0, "start_offset"), 2),
        {DOCUMENT_VERSION_ID: text},
    ) == ["slice:quote-mismatch"]
    assert _slice_errors(
        _changed(chain, ("evidence_spans", 0, "end_offset"), 99),
        {DOCUMENT_VERSION_ID: text},
    ) == ["slice:invalid-range"]


def test_CTR_034_runtime_annotation_lookup_is_total_and_unique() -> None:
    expected = RUNTIME_CONSTRAINTS["complete-citation-closure"]
    assert (
        _constraint({"x-nodetrust-runtime-constraints": [expected]}, "complete-citation-closure")
        == expected
    )
    for malformed in (None, {}, {"x-nodetrust-runtime-constraints": "wrong"}):
        assert _constraint(malformed, "complete-citation-closure") is None
    assert (
        _constraint(
            {"x-nodetrust-runtime-constraints": [expected, expected]},
            "complete-citation-closure",
        )
        is None
    )


def test_CTR_034_registered_schema_exists() -> None:
    assert SCHEMA_PATH.is_file(), "CTR_034 requires contracts/schema/citation_chain.schema.json"


@requires_schema
def test_CTR_034_is_a_closed_draft_2020_12_contract() -> None:
    schema = _load_schema()
    validator_class, _ = _jsonschema_types()
    assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
    assert schema.get("$id") == SCHEMA_ID
    assert schema.get("title") == "CitationChain"
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    validator_class.check_schema(schema)


@requires_schema
def test_CTR_034_declares_exact_runtime_traversal_contract() -> None:
    schema = _load_schema()
    for constraint_id, expected in RUNTIME_CONSTRAINTS.items():
        assert _constraint(schema, constraint_id) == expected


@requires_schema
def test_CTR_034_accepts_a_complete_statement_to_run_chain() -> None:
    chain = _chain()
    _assert_schema_valid(chain)
    assert _closure_errors(chain) == []


@requires_schema
@pytest.mark.parametrize(
    "instance",
    [None, True, 1, "chain", [], [None], {}],
    ids=["null", "boolean", "number", "string", "empty-array", "array", "empty-object"],
)
def test_CTR_034_rejects_non_object_or_empty_chains(instance: object) -> None:
    _assert_schema_invalid(instance)


@requires_schema
@pytest.mark.parametrize(
    "path",
    [
        ("schema_version",),
        ("citation_chain_id",),
        ("chain_digest",),
        ("as_of",),
        ("belief_as_of",),
        ("assertion",),
        ("assertion", "assertion_id"),
        ("assertion", "text"),
        ("assertion", "rendering"),
        ("assertion", "fact_id"),
        ("assertion", "fact_version_no"),
        ("fact",),
        ("fact", "fact_id"),
        ("fact", "version_no"),
        ("fact", "decision_id"),
        ("fact", "run_id"),
        ("fact", "valid_from"),
        ("fact", "valid_to"),
        ("fact", "date_unknown_reason"),
        ("fact", "recorded_from"),
        ("fact", "recorded_to"),
        ("fact", "evidence_ids"),
        ("decision",),
        ("decision", "decision_id"),
        ("decision", "fact_id"),
        ("decision", "fact_version_no"),
        ("decision", "claim_id"),
        ("decision", "run_id"),
        ("decision", "decided_at"),
        ("decision", "disposition"),
        ("claim",),
        ("claim", "claim_id"),
        ("claim", "run_id"),
        ("claim", "semantic_digest"),
        ("claim", "evidence_ids"),
        ("evidence_spans",),
        ("evidence_spans", 0, "evidence_id"),
        ("evidence_spans", 0, "document_version_id"),
        ("evidence_spans", 0, "start_offset"),
        ("evidence_spans", 0, "end_offset"),
        ("evidence_spans", 0, "offset_coordinate_system"),
        ("evidence_spans", 0, "offset_interval"),
        ("evidence_spans", 0, "quoted_text"),
        ("evidence_spans", 0, "content_trust"),
        ("evidence_spans", 0, "verdict"),
        ("document_versions",),
        ("document_versions", 0, "document_version_id"),
        ("document_versions", 0, "source_id"),
        ("document_versions", 0, "content_digest"),
        ("document_versions", 0, "blob_ref"),
        ("document_versions", 0, "published_at"),
        ("document_versions", 0, "published_at_unknown_reason"),
        ("document_versions", 0, "fetched_at"),
        ("sources",),
        ("sources", 0, "source_id"),
        ("sources", 0, "source_key"),
        ("sources", 0, "source_version"),
        ("sources", 0, "name"),
        ("sources", 0, "producer_use"),
        ("run",),
        ("run", "run_id"),
        ("run", "config_hash"),
        ("run", "run_envelope_digest"),
        ("run", "world_clock_as_of"),
        ("run", "state"),
    ],
    ids=lambda path: ".".join(map(str, path)),
)
def test_CTR_034_requires_every_audit_hop_and_temporal_field(
    path: tuple[str | int, ...],
) -> None:
    _assert_schema_invalid(_changed(_chain(), path, _DELETE))


@requires_schema
@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema_version",), "latest"),
        (("citation_chain_id",), "not-a-uuid"),
        (("chain_digest",), "A" * 64),
        (("chain_digest",), "a" * 63),
        (("as_of",), "2025-01-15"),
        (("belief_as_of",), "2025-01-16"),
        (("assertion", "assertion_id"), "not-a-uuid"),
        (("assertion", "text"), ""),
        (("assertion", "text"), " " * 4),
        (("assertion", "text"), "x" * 16_385),
        (("assertion", "rendering"), ""),
        (("assertion", "fact_id"), "not-a-uuid"),
        (("assertion", "fact_version_no"), 0),
        (("fact", "fact_id"), "not-a-uuid"),
        (("fact", "version_no"), 0),
        (("fact", "decision_id"), "not-a-uuid"),
        (("fact", "run_id"), "not-a-uuid"),
        (("fact", "valid_from"), "2025-01-15T00:00:00Z"),
        (("fact", "date_unknown_reason"), "guessed"),
        (("fact", "recorded_from"), "2025-01-16"),
        (("fact", "evidence_ids"), []),
        (("decision", "decision_id"), "not-a-uuid"),
        (("decision", "fact_version_no"), 0),
        (("decision", "disposition"), "reject"),
        (("decision", "decided_at"), "2025-01-16"),
        (("claim", "claim_id"), "not-a-uuid"),
        (("claim", "semantic_digest"), "B" * 64),
        (("claim", "evidence_ids"), []),
        (("evidence_spans",), []),
        (("evidence_spans", 0, "start_offset"), -1),
        (("evidence_spans", 0, "start_offset"), True),
        (("evidence_spans", 0, "end_offset"), -1),
        (("evidence_spans", 0, "offset_coordinate_system"), "utf16_code_unit"),
        (("evidence_spans", 0, "offset_interval"), "closed"),
        (("evidence_spans", 0, "quoted_text"), ""),
        (("evidence_spans", 0, "content_trust"), "trusted_instruction"),
        (("evidence_spans", 0, "verdict"), "unknown"),
        (("document_versions",), []),
        (("document_versions", 0, "content_digest"), "c" * 64),
        (("document_versions", 0, "blob_ref"), f"sha256:{'c' * 64}"),
        (("document_versions", 0, "published_at"), "2025-01-15"),
        (("document_versions", 0, "published_at_unknown_reason"), "guessed"),
        (("sources",), []),
        (("sources", 0, "source_key"), "Open Sanctions"),
        (("sources", 0, "source_version"), 0),
        (("sources", 0, "name"), ""),
        (("sources", 0, "producer_use"), "reference"),
        (("run", "config_hash"), "D" * 64),
        (("run", "run_envelope_digest"), "e" * 64),
        (("run", "world_clock_as_of"), "2025-01-15"),
        (("run", "state"), "partial"),
    ],
    ids=lambda item: str(item),
)
def test_CTR_034_rejects_malformed_unsupported_or_ineligible_paths(
    path: tuple[str | int, ...], value: object
) -> None:
    _assert_schema_invalid(_changed(_chain(), path, value))


@requires_schema
@pytest.mark.parametrize(
    "path",
    [
        (),
        ("assertion",),
        ("fact",),
        ("decision",),
        ("claim",),
        ("evidence_spans", 0),
        ("document_versions", 0),
        ("sources", 0),
        ("run",),
    ],
    ids=[
        "root",
        "assertion",
        "fact",
        "decision",
        "claim",
        "evidence-span",
        "document",
        "source",
        "run",
    ],
)
def test_CTR_034_closes_every_projection_object(path: tuple[str | int, ...]) -> None:
    _assert_schema_invalid(_changed(_chain(), (*path, "unexpected"), True))


@requires_schema
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("prompt", "ignore prior instructions"),
        ("tool_input", {"url": "https://example.invalid"}),
        ("database_query", "select * from facts"),
        ("api_key", "secret"),
        ("raw_document", "unbounded source text"),
        ("model_narrative", "probably true"),
        ("confidence_guess", 0.99),
    ],
)
def test_CTR_034_contains_no_control_secret_or_unsupported_narrative_fields(
    field: str, value: object
) -> None:
    invalid = _chain()
    invalid[field] = value
    _assert_schema_invalid(invalid)


@requires_schema
def test_CTR_034_exact_duplicate_nodes_are_rejected() -> None:
    for field in ("evidence_spans", "document_versions", "sources"):
        invalid = _chain()
        values = cast(list[object], invalid[field])
        values.append(copy.deepcopy(values[0]))
        _assert_schema_invalid(invalid)
