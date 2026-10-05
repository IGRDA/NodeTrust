from copy import deepcopy
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from nodetrust_resolution import bind_source_mentions


def example() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return (
        {
            "claim_id": "claim",
            "predicate": "OFFICER_OF",
            "subject_ref": {"kind": "mention", "entity_id": None, "mention_text": "Jane Doe"},
            "object_ref": {
                "kind": "mention",
                "entity_id": None,
                "mention_text": "Example Corporation",
            },
        },
        [
            {
                "evidence_id": "evidence",
                "document_version_id": "document",
                "quoted_text": "Jane Doe is chief executive officer of Example Corporation.",
                "entailment": {"verdict": "entailed"},
            }
        ],
    )


def test_candidate_binding_preserves_signed_claim_and_never_merges_across_documents() -> None:
    claim, evidence = example()
    original = deepcopy(claim)
    first = bind_source_mentions(claim, evidence)
    assert first is not None
    assert claim == original
    assert [p["type"] for p in first[1]] == ["Person", "Company"]
    assert all(p["identity_state"] == "candidate" for p in first[1])
    assert bind_source_mentions(claim, evidence) == first
    evidence[0]["document_version_id"] = "another document"
    second = bind_source_mentions(claim, evidence)
    assert second and second[0]["subject_ref"]["entity_id"] != first[0]["subject_ref"]["entity_id"]


def test_unentailed_ambiguous_or_unnamed_mentions_do_not_bind() -> None:
    claim, evidence = example()
    evidence[0]["entailment"]["verdict"] = "not_entailed"
    assert bind_source_mentions(claim, evidence) is None
    evidence[0]["entailment"]["verdict"] = "entailed"
    claim["object_ref"]["mention_text"] = "Other Company"
    assert bind_source_mentions(claim, evidence) is None
    claim["predicate"] = "HAS_ADDRESS"  # The subject type is ambiguous.
    assert bind_source_mentions(claim, evidence) is None


def test_typographic_hyphens_match_but_substrings_do_not() -> None:
    claim, evidence = example()
    claim["object_ref"]["mention_text"] = "The Coca-Cola Company"
    evidence[0]["quoted_text"] = "Jane Doe is CEO of The Coca&#x2011;Cola Company."
    assert bind_source_mentions(claim, evidence) is not None
    claim["subject_ref"]["mention_text"] = "Jane"
    evidence[0]["quoted_text"] = "Janet Doe is CEO of The Coca&#x2011;Cola Company."
    assert bind_source_mentions(claim, evidence) is None


@pytest.mark.parametrize(
    ("name", "proper"),
    [
        ("His wife", False),
        ("its CEO", False),
        ("the company", False),
        ("the Spanish corporation", False),
        ("the American company", False),
        ("Grupo", False),
        ("la Sociedad", False),
        ("This bank", False),
        ("Hortensia Herrero", True),
        ("The Coca-Cola Company", True),
        ("The PNC Financial Services Group", True),
        ("Banco Bilbao Vizcaya Argentaria, S.A.", True),
        ("mercadona", False),
        ("阿里巴巴", True),
    ],
)
def test_only_names_become_candidate_entities(name: str, proper: bool) -> None:
    from nodetrust_resolution.mentions import _is_proper_name

    assert _is_proper_name(name) is proper


def test_el_corte_ingles_is_not_replaced_by_a_generic_company_candidate() -> None:
    """Regression: the El País quote said 'the Spanish corporation', not El Corte Inglés."""
    claim, evidence = example()
    claim["subject_ref"]["mention_text"] = "Sheik Hamad bin Jassim bin Jaber Al Thani"
    claim["object_ref"]["mention_text"] = "the Spanish corporation"
    evidence[0]["quoted_text"] = (
        "Sheik Hamad bin Jassim bin Jaber Al Thani will become a board member "
        "and major stockholder in the Spanish corporation"
    )
    assert bind_source_mentions(claim, evidence) is None


def test_el_corte_ingles_board_quote_does_not_create_a_company_named_grupo() -> None:
    """The live Catena quote said 'del Grupo' without naming a legal entity."""
    claim, evidence = example()
    claim["subject_ref"]["mention_text"] = "Javier Catena"
    claim["object_ref"]["mention_text"] = "Grupo"
    evidence[0]["quoted_text"] = (
        "el consejo de administración por unanimidad aprobó el nombramiento "
        "de Javier Catena como consejero del Grupo"
    )
    assert bind_source_mentions(claim, evidence) is None


@given(
    country=st.sampled_from(["Spanish", "British", "American", "European", "French", "German"]),
    noun=st.sampled_from(["company", "corporation", "group", "firm", "business"]),
)
def test_a_geographic_description_never_becomes_a_company_name(country: str, noun: str) -> None:
    from nodetrust_resolution.mentions import _is_proper_name

    assert not _is_proper_name(f"the {country} {noun}")


@given(noun=st.sampled_from(["Grupo", "Sociedad", "Empresa", "Compañía"]))
def test_generic_spanish_company_noun_is_never_a_candidate(noun: str) -> None:
    from nodetrust_resolution.mentions import _is_proper_name

    assert not _is_proper_name(noun)


TARGET = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("MERCADONA SA", "mercadona"),
        ("Mercadona, S.A.", "mercadona"),
        ("TELEFONICA, S.A.", "telefonica"),
        ("Telefónica", "telefonica"),
        ("Banco Bilbao Vizcaya Argentaria, S.A.", "banco bilbao vizcaya argentaria"),
        ("The Coca-Cola Company", "the coca cola"),
        ("IRIZAR S. COOP", "irizar"),
        ("Irizar, S.Coop.", "irizar"),
        ("Irizar Sociedad Cooperativa", "irizar"),
        ("IRIZAR MEXICO SA DE CV", "irizar mexico"),
        ("Grupo Bimbo, S.A.B. de C.V.", "grupo bimbo"),
        ("EL CORTE INGLES SA", "el corte ingles"),
        ("El Corte Inglés, S.A.", "el corte ingles"),
        ("REPSOL SA", "repsol"),
    ],
)
def test_company_names_compare_without_case_accents_or_legal_form(name: str, key: str) -> None:
    from nodetrust_resolution.mentions import name_key

    assert name_key(name) == key


def test_only_the_research_targets_own_names_link_to_it() -> None:
    from nodetrust_resolution import link_research_target

    claim, _ = example()
    claim["object_ref"]["mention_text"] = "Mercadona"
    linked = link_research_target(claim, TARGET, ["MERCADONA SA", "Mercadona"])
    assert linked["object_ref"] == {
        "kind": "resolved", "entity_id": TARGET, "mention_text": "Mercadona"
    }
    assert linked["subject_ref"]["kind"] == "mention"  # Jane Doe is not the target
    assert claim["object_ref"]["kind"] == "mention"  # the signed claim is never modified

    claim["object_ref"]["mention_text"] = "Mercadona Online"
    assert link_research_target(claim, TARGET, ["MERCADONA SA"])["object_ref"]["kind"] == "mention"


@pytest.mark.parametrize(
    ("mention", "links"),
    [
        ("BBVA", True),
        ("B.B.V.A.", True),
        ("bbva", False),  # not written as an initialism
        ("BBVA USA", False),  # a different company that shares the letters
        ("BBV", False),
    ],
)
def test_the_targets_initialism_links_only_when_written_as_one(mention: str, links: bool) -> None:
    from nodetrust_resolution import link_research_target

    claim, _ = example()
    claim["object_ref"]["mention_text"] = mention
    linked = link_research_target(
        claim, TARGET, ["BANCO BILBAO VIZCAYA ARGENTARIA SOCIEDAD ANONIMA"]
    )
    assert (linked["object_ref"]["kind"] == "resolved") is links


def test_a_person_named_beside_the_target_becomes_a_candidate_linked_to_it() -> None:
    from nodetrust_resolution import link_research_target

    claim, evidence = example()
    claim["object_ref"]["mention_text"] = "Example"
    evidence[0]["quoted_text"] = "Jane Doe is chief executive officer of Example."
    bound = bind_source_mentions(link_research_target(claim, TARGET, ["EXAMPLE HOLDINGS SA"]), evidence)
    # "Example" is not a recorded name of "Example Holdings", so nothing links: both stay candidates.
    assert bound is not None and bound[0]["object_ref"]["entity_id"] != TARGET

    claim["object_ref"]["mention_text"] = "Example Corporation"
    evidence[0]["quoted_text"] = "Jane Doe is chief executive officer of Example Corporation."
    bound = bind_source_mentions(link_research_target(claim, TARGET, ["EXAMPLE CORPORATION SA"]), evidence)
    assert bound is not None
    assert bound[0]["object_ref"]["entity_id"] == TARGET
    assert [entity["name"] for entity in bound[1]] == ["Jane Doe"]


def test_a_linked_target_must_still_be_named_in_the_quote() -> None:
    from nodetrust_resolution import link_research_target

    claim, evidence = example()
    evidence[0]["quoted_text"] = "Jane Doe is chief executive officer."
    linked = link_research_target(claim, TARGET, ["Example Corporation"])
    assert bind_source_mentions(linked, evidence) is None


def test_a_surname_alone_does_not_become_a_person() -> None:
    claim, evidence = example()
    claim["subject_ref"]["mention_text"] = "Doe"
    assert bind_source_mentions(claim, evidence) is None


@pytest.mark.parametrize(
    ("name", "full"),
    [
        ("Juan Roig", True),
        ("Juan Roig Alfonso", True),
        ("Ursula von der Leyen", True),
        ("Herrero", False),
        ("Herrero and her husband", False),
        ("Roig Family SL", False),
    ],
)
def test_only_full_personal_names_become_people(name: str, full: bool) -> None:
    from nodetrust_resolution.mentions import _full_person_name

    assert _full_person_name(name) is full


def test_a_named_owner_of_the_target_company_becomes_a_candidate() -> None:
    from nodetrust_resolution import link_research_target

    claim, evidence = example()
    claim["predicate"] = "OWNS"
    claim["object_ref"]["mention_text"] = "Example Corporation"
    evidence[0]["quoted_text"] = "Jane Doe is the majority owner of Example Corporation."
    assert bind_source_mentions(claim, evidence) is None  # without a target: never
    bound = bind_source_mentions(link_research_target(claim, TARGET, ["EXAMPLE CORPORATION SA"]), evidence)
    assert bound is not None
    assert bound[0]["object_ref"]["entity_id"] == TARGET
    assert [(e["name"], e["type"]) for e in bound[1]] == [("Jane Doe", "Person")]

    claim["subject_ref"]["mention_text"] = "Doe and her husband"
    evidence[0]["quoted_text"] = "Doe and her husband own Example Corporation."
    assert bind_source_mentions(link_research_target(claim, TARGET, ["EXAMPLE CORPORATION SA"]), evidence) is None
