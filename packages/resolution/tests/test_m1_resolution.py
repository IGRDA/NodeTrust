"""BEH-014 and INV-050..INV-055: conservative, reversible identity resolution."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from pathlib import Path
from types import ModuleType
from typing import Protocol, cast, runtime_checkable
from uuid import UUID

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_ROOT = REPO_ROOT / "packages" / "resolution"
SOURCE_PACKAGE = PACKAGE_ROOT / "src" / "nodetrust_resolution"
DECISION_SCHEMA = REPO_ROOT / "contracts" / "schema" / "resolution_decision.schema.json"

LEFT_REF = "10000000-0000-4000-8000-000000000001"
RIGHT_REF = "20000000-0000-4000-8000-000000000002"
THIRD_REF = "30000000-0000-4000-8000-000000000003"
EVIDENCE_LEFT = "40000000-0000-4000-8000-000000000004"
EVIDENCE_RIGHT = "50000000-0000-4000-8000-000000000005"
NAMING_EVIDENCE = "60000000-0000-4000-8000-000000000006"
UNRELATED_EVIDENCE = "90000000-0000-4000-8000-000000000009"
DECIDED_AT = "2026-09-08T12:00:00Z"
DECIDER_VERSION = "m1-resolution-policy-v1"

DECISION_FIELDS = frozenset(
    {
        "decision_id",
        "left_ref",
        "right_ref",
        "outcome",
        "method",
        "evidence_ids",
        "signals",
        "abstain_reason",
        "promotes_placeholder",
        "reversible_snapshot",
        "decided_at",
        "decider_version",
    }
)

FORBIDDEN_IMPORT_ROOTS = frozenset(
    {
        "anthropic",
        "httpx",
        "litellm",
        "nodetrust_adjudication",
        "nodetrust_models",
        "nodetrust_storage",
        "openai",
        "psycopg",
        "requests",
        "sqlalchemy",
    }
)

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]
CandidateRetriever = Callable[[Mapping[str, object], Sequence[Mapping[str, object]]], Iterable[str]]


class _Resolver(Protocol):
    def candidates(
        self,
        subject: Mapping[str, object],
        population: Sequence[Mapping[str, object]],
    ) -> Iterable[str]: ...

    def resolve(
        self,
        left: Mapping[str, object],
        right: Mapping[str, object],
        *,
        evidence_ids: Sequence[str],
        decided_at: str,
        decider_version: str,
    ) -> object: ...


class _ResolverType(Protocol):
    def __call__(self, *, candidate_retriever: CandidateRetriever | None = None) -> _Resolver: ...


@runtime_checkable
class _ModelDump(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


def _load_public_module() -> ModuleType | None:
    if importlib.util.find_spec("nodetrust_resolution") is None:
        return None
    return importlib.import_module("nodetrust_resolution")


def _load_resolver_type() -> _ResolverType | None:
    module = _load_public_module()
    if module is None:
        return None
    candidate = getattr(module, "Resolver", None)
    if not callable(candidate):
        return None
    return cast(_ResolverType, candidate)


def _require_resolver_type() -> _ResolverType:
    resolver_type = _load_resolver_type()
    if resolver_type is None:
        pytest.skip("dependent resolution behavior awaits the public Resolver surface")
    return resolver_type


def _identifier(
    namespace: str,
    value: str,
    jurisdiction: str,
    evidence_id: str,
) -> JsonObject:
    return {
        "namespace": namespace,
        "value": value,
        "jurisdiction": jurisdiction,
        "evidence_id": evidence_id,
    }


def _entity(
    entity_ref: str,
    *,
    name: str | None,
    entity_kind: str = "organization",
    identity_state: str = "resolved",
    identifiers: Sequence[JsonObject] = (),
    domains: Sequence[str] = (),
    jurisdiction: str | None = None,
    organization_ref: str | None = None,
    role: str | None = None,
    valid_from: str | None = None,
    valid_to: str | None = None,
    naming_evidence_ids: Sequence[str] = (),
) -> JsonObject:
    return {
        "entity_ref": entity_ref,
        "entity_kind": entity_kind,
        "identity_state": identity_state,
        "display_name": name,
        "identifiers": [deepcopy(identifier) for identifier in identifiers],
        "domains": list(domains),
        "jurisdiction": jurisdiction,
        "organization_ref": organization_ref,
        "role": role,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "naming_evidence_ids": list(naming_evidence_ids),
    }


def _decision(value: object) -> dict[str, object]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, _ModelDump):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return cast(dict[str, object], asdict(value))
    raise AssertionError("Resolver.resolve must return the ResolutionDecision boundary")


def _schema_property_names() -> set[str]:
    schema = cast(JsonObject, json.loads(DECISION_SCHEMA.read_text(encoding="utf-8")))
    properties = cast(dict[str, JsonValue], schema["properties"])
    return set(properties)


def _assert_uuid(value: object) -> None:
    assert isinstance(value, str)
    assert str(UUID(value)) == value


def _assert_closed_decision(decision: dict[str, object]) -> None:
    assert set(decision) == DECISION_FIELDS
    _assert_uuid(decision["decision_id"])
    assert decision["outcome"] in {"merge", "distinct", "abstain"}
    assert decision["method"] in {"strong_identifier", "contextual", "manual", "probabilistic"}
    assert decision["decided_at"] == DECIDED_AT
    assert decision["decider_version"] == DECIDER_VERSION
    assert isinstance(decision["evidence_ids"], (list, tuple))
    for evidence_id in cast(Sequence[object], decision["evidence_ids"]):
        _assert_uuid(evidence_id)
    assert isinstance(decision["signals"], Mapping)
    assert set(cast(Mapping[str, object], decision["signals"])) == {
        "shared_strong_identifier",
        "jurisdiction_match",
        "incorporation_date_match",
        "officer_overlap",
        "address_match",
        "temporal_plausible",
        "name_similarity",
        "shared_domain",
    }
    if decision["outcome"] == "abstain":
        assert isinstance(decision["abstain_reason"], str)
        assert decision["abstain_reason"].strip()
    else:
        assert decision["abstain_reason"] is None
    assert isinstance(decision["promotes_placeholder"], bool)


def _resolve(
    left: JsonObject,
    right: JsonObject,
    *,
    evidence_ids: Sequence[str] = (),
    candidate_retriever: CandidateRetriever | None = None,
) -> dict[str, object]:
    resolver = _require_resolver_type()(candidate_retriever=candidate_retriever)
    result = resolver.resolve(
        left,
        right,
        evidence_ids=evidence_ids,
        decided_at=DECIDED_AT,
        decider_version=DECIDER_VERSION,
    )
    decision = _decision(result)
    _assert_closed_decision(decision)
    return decision


def _snapshot_records(
    decision: Mapping[str, object],
) -> tuple[dict[str, object], dict[str, object]]:
    snapshot = decision["reversible_snapshot"]
    assert isinstance(snapshot, Mapping), "a merge must retain both prior identity records"
    left = snapshot.get("left")
    right = snapshot.get("right")
    assert isinstance(left, Mapping)
    assert isinstance(right, Mapping)
    return dict(left), dict(right)


def test_beh_014_public_resolution_surface_exists() -> None:
    """One explicit post-collection RED; behavior skips until Resolver exists."""
    module = _load_public_module()
    assert module is not None, "BEH-014 requires the public nodetrust_resolution package"
    assert _load_resolver_type() is not None, "T098 requires a public Resolver"


def test_resolution_decision_harness_matches_the_binding_schema() -> None:
    assert _schema_property_names() == DECISION_FIELDS


def test_exact_strong_identifier_merges_with_evidence_and_reversible_snapshot() -> None:
    left_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_LEFT)
    right_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_RIGHT)
    left = _entity(LEFT_REF, name="Acme Holdings Ltd", identifiers=(left_identifier,))
    right = _entity(RIGHT_REF, name="ACME Holdings", identifiers=(right_identifier,))

    decision = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))

    assert decision["outcome"] == "merge"
    assert decision["method"] == "strong_identifier"
    assert list(cast(Sequence[object], decision["evidence_ids"])) == [
        EVIDENCE_LEFT,
        EVIDENCE_RIGHT,
    ]
    signals = cast(Mapping[str, object], decision["signals"])
    assert signals["shared_strong_identifier"] is not None
    assert decision["promotes_placeholder"] is False
    assert _snapshot_records(decision) == (left, right)


def test_registry_identifier_includes_jurisdiction() -> None:
    left = _entity(
        LEFT_REF,
        name="Northstar Trading",
        identifiers=(_identifier("company_registry", "12345", "GB", EVIDENCE_LEFT),),
    )
    right = _entity(
        RIGHT_REF,
        name="Northstar Trading",
        identifiers=(_identifier("company_registry", "12345", "US", EVIDENCE_RIGHT),),
    )

    decision = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))

    assert decision["outcome"] != "merge"
    signals = cast(Mapping[str, object], decision["signals"])
    assert signals["shared_strong_identifier"] is None


def test_similar_people_with_conflicting_identifiers_remain_distinct() -> None:
    left = _entity(
        LEFT_REF,
        name="Alex Kim",
        entity_kind="person",
        identifiers=(_identifier("director_registry", "DIR-101", "GB", EVIDENCE_LEFT),),
        organization_ref="70000000-0000-4000-8000-000000000007",
        role="director",
    )
    right = _entity(
        RIGHT_REF,
        name="Alex Kimm",
        entity_kind="person",
        identifiers=(_identifier("director_registry", "DIR-202", "GB", EVIDENCE_RIGHT),),
        organization_ref="80000000-0000-4000-8000-000000000008",
        role="director",
    )

    decision = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))

    assert decision["outcome"] == "distinct"
    assert list(cast(Sequence[object], decision["evidence_ids"])) == [
        EVIDENCE_LEFT,
        EVIDENCE_RIGHT,
    ]
    assert decision["reversible_snapshot"] is None


@pytest.mark.parametrize(
    ("domains", "name"),
    [
        ((), "Sam Lee"),
        (("group.example",), "Sam Lee"),
        (("group.example",), "Sam Leigh"),
    ],
)
def test_name_or_shared_domain_without_identity_evidence_records_abstention(
    domains: Sequence[str],
    name: str,
) -> None:
    left = _entity(LEFT_REF, name=name, entity_kind="person", domains=domains)
    right = _entity(RIGHT_REF, name=name, entity_kind="person", domains=domains)

    decision = _resolve(left, right)

    assert decision["outcome"] == "abstain"
    assert decision["method"] == "contextual"
    assert decision["evidence_ids"] == []
    assert decision["reversible_snapshot"] is None


def test_candidate_retrieval_order_and_duplicates_cannot_decide_or_destabilize() -> None:
    left = _entity(LEFT_REF, name="Jordan Patel", entity_kind="person")
    right = _entity(RIGHT_REF, name="Jordan Patel", entity_kind="person")
    third = _entity(THIRD_REF, name="Jordon Patel", entity_kind="person")
    population = (third, right)

    def reversed_with_duplicate(
        _subject: Mapping[str, object],
        _population: Sequence[Mapping[str, object]],
    ) -> Iterable[str]:
        return (THIRD_REF, RIGHT_REF, RIGHT_REF)

    def forward(
        _subject: Mapping[str, object],
        _population: Sequence[Mapping[str, object]],
    ) -> Iterable[str]:
        return (RIGHT_REF, THIRD_REF)

    resolver_type = _require_resolver_type()
    first_resolver = resolver_type(candidate_retriever=reversed_with_duplicate)
    second_resolver = resolver_type(candidate_retriever=forward)
    first = tuple(first_resolver.candidates(left, population))
    second = tuple(second_resolver.candidates(left, population))

    assert first == second == tuple(sorted({RIGHT_REF, THIRD_REF}))
    decision = _decision(
        first_resolver.resolve(
            left,
            right,
            evidence_ids=(),
            decided_at=DECIDED_AT,
            decider_version=DECIDER_VERSION,
        )
    )
    _assert_closed_decision(decision)
    assert decision["outcome"] == "abstain"
    assert decision["method"] not in {"probabilistic", "manual"}


def test_strong_identifier_candidates_do_not_depend_on_similarity_backend() -> None:
    subject_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_LEFT)
    exact_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_RIGHT)
    subject = _entity(LEFT_REF, name="Acme", identifiers=(subject_identifier,))
    exact = _entity(
        RIGHT_REF,
        name="Entirely Different Name",
        identifiers=(exact_identifier,),
    )
    distractor = _entity(THIRD_REF, name="Acme", identifiers=())

    def no_candidates(
        _subject: Mapping[str, object],
        _population: Sequence[Mapping[str, object]],
    ) -> Iterable[str]:
        return ()

    resolver = _require_resolver_type()(candidate_retriever=no_candidates)

    assert tuple(resolver.candidates(subject, (distractor, exact))) == (RIGHT_REF,)


def test_placeholder_promotion_requires_naming_evidence_and_is_reversible() -> None:
    placeholder_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_LEFT)
    named_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_RIGHT)
    placeholder = _entity(
        LEFT_REF,
        name=None,
        identity_state="placeholder",
        identifiers=(placeholder_identifier,),
        naming_evidence_ids=(NAMING_EVIDENCE,),
    )
    named = _entity(
        RIGHT_REF,
        name="Acme Holdings Ltd",
        identifiers=(named_identifier,),
    )

    promoted = _resolve(
        placeholder,
        named,
        evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT, NAMING_EVIDENCE),
    )
    unrelated = _resolve(
        placeholder,
        named,
        evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT, UNRELATED_EVIDENCE),
    )
    preserved = _resolve(
        placeholder,
        named,
        evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT),
    )

    assert promoted["outcome"] == "merge"
    assert promoted["promotes_placeholder"] is True
    assert list(cast(Sequence[object], promoted["evidence_ids"])) == [
        EVIDENCE_LEFT,
        EVIDENCE_RIGHT,
        NAMING_EVIDENCE,
    ]
    assert _snapshot_records(promoted) == (placeholder, named)
    assert unrelated["outcome"] == "abstain"
    assert unrelated["promotes_placeholder"] is False
    assert preserved["outcome"] == "abstain"
    assert preserved["promotes_placeholder"] is False
    assert preserved["reversible_snapshot"] is None


def test_repeated_resolution_is_deterministic() -> None:
    left_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_LEFT)
    right_identifier = _identifier("lei", "529900T8BM49AURSDO55", "GB", EVIDENCE_RIGHT)
    left = _entity(LEFT_REF, name="Acme", identifiers=(left_identifier,))
    right = _entity(RIGHT_REF, name="ACME", identifiers=(right_identifier,))

    first = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))
    repeated = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))

    assert repeated == first


@settings(max_examples=40, deadline=None)
@given(
    stem=st.text(
        alphabet=st.characters(categories=("Ll", "Lu"), max_codepoint=0x024F),
        min_size=2,
        max_size=24,
    ).filter(str.strip),
    share_domain=st.booleans(),
)
def test_inv_050_names_alone_never_merge(stem: str, share_domain: bool) -> None:
    domains = ("shared.example",) if share_domain else ()
    left = _entity(LEFT_REF, name=stem, entity_kind="person", domains=domains)
    right = _entity(RIGHT_REF, name=f"{stem} ", entity_kind="person", domains=domains)

    decision = _resolve(left, right)

    assert decision["outcome"] != "merge"


@settings(max_examples=30, deadline=None)
@given(
    registry_value=st.from_regex(r"[A-Z0-9]{1,16}", fullmatch=True),
    left_jurisdiction=st.sampled_from(("GB", "US", "DE", "FR")),
    right_jurisdiction=st.sampled_from(("CA", "NL", "ES", "JP")),
)
def test_inv_052_equal_bare_registry_numbers_across_jurisdictions_never_merge(
    registry_value: str,
    left_jurisdiction: str,
    right_jurisdiction: str,
) -> None:
    left = _entity(
        LEFT_REF,
        name="Example Company",
        identifiers=(
            _identifier(
                "company_registry",
                registry_value,
                left_jurisdiction,
                EVIDENCE_LEFT,
            ),
        ),
    )
    right = _entity(
        RIGHT_REF,
        name="Example Company",
        identifiers=(
            _identifier(
                "company_registry",
                registry_value,
                right_jurisdiction,
                EVIDENCE_RIGHT,
            ),
        ),
    )

    decision = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))

    assert decision["outcome"] != "merge"


@settings(max_examples=30, deadline=None)
@given(
    identifier_value=st.from_regex(r"[A-Z0-9]{4,20}", fullmatch=True),
    left_name=st.text(
        alphabet=st.characters(categories=("Ll", "Lu"), max_codepoint=0x024F),
        min_size=2,
        max_size=24,
    ).filter(str.strip),
    right_name=st.text(
        alphabet=st.characters(categories=("Ll", "Lu"), max_codepoint=0x024F),
        min_size=2,
        max_size=24,
    ).filter(str.strip),
)
def test_inv_055_every_merge_retains_both_prior_identities(
    identifier_value: str,
    left_name: str,
    right_name: str,
) -> None:
    left_identifier = _identifier("lei", identifier_value, "GB", EVIDENCE_LEFT)
    right_identifier = _identifier("lei", identifier_value, "GB", EVIDENCE_RIGHT)
    left = _entity(LEFT_REF, name=left_name, identifiers=(left_identifier,))
    right = _entity(RIGHT_REF, name=right_name, identifiers=(right_identifier,))

    decision = _resolve(left, right, evidence_ids=(EVIDENCE_LEFT, EVIDENCE_RIGHT))

    assert decision["outcome"] == "merge"
    assert _snapshot_records(decision) == (left, right)


@pytest.mark.parametrize(
    "bad_identifier",
    [
        {
            "namespace": "company_registry",
            "value": "12345",
            "evidence_id": EVIDENCE_LEFT,
        },
        {
            "namespace": "company_registry",
            "value": "12345",
            "jurisdiction": "",
            "evidence_id": EVIDENCE_LEFT,
        },
        {
            "namespace": "",
            "value": "12345",
            "jurisdiction": "GB",
            "evidence_id": EVIDENCE_LEFT,
        },
        {
            "namespace": "company_registry",
            "value": "",
            "jurisdiction": "GB",
            "evidence_id": EVIDENCE_LEFT,
        },
    ],
)
def test_incomplete_identifier_tuple_is_rejected(bad_identifier: JsonObject) -> None:
    left = _entity(LEFT_REF, name="Acme", identifiers=(bad_identifier,))
    right = _entity(RIGHT_REF, name="Acme", identifiers=(bad_identifier,))
    resolver = _require_resolver_type()()

    with pytest.raises(ValueError, match="identifier|jurisdiction|namespace|value"):
        resolver.resolve(
            left,
            right,
            evidence_ids=(EVIDENCE_LEFT,),
            decided_at=DECIDED_AT,
            decider_version=DECIDER_VERSION,
        )


def test_resolution_package_has_no_eager_database_network_or_model_dependency() -> None:
    if not SOURCE_PACKAGE.is_dir():
        pytest.skip("resolution package implementation is not present")

    violations: list[str] = []
    for path in sorted(SOURCE_PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: tuple[str, ...] = ()
            if isinstance(node, ast.Import):
                imported = tuple(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported = (node.module,)
            for module_name in imported:
                root = module_name.split(".", maxsplit=1)[0]
                if root in FORBIDDEN_IMPORT_ROOTS:
                    line = getattr(node, "lineno", 0)
                    violations.append(f"{path.relative_to(REPO_ROOT)}:{line}: {module_name}")

    assert not violations, "resolution acquired a DB/network/model dependency:\n" + "\n".join(
        violations
    )
