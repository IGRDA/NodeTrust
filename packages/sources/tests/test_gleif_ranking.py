"""Register search ranking: the company the analyst named comes first."""

from nodetrust_sources.gleif_seed import rank_register_matches


def row(lei: str, name: str, status: str = "ISSUED", entity: str = "ACTIVE") -> dict[str, str | None]:
    return {"lei": lei, "name": name, "jurisdiction": "ES", "entity_status": entity, "registration_status": status}


def test_a_cooperative_parent_ranks_before_subsidiaries_sharing_its_name() -> None:
    # Regression (2026-09-26): "Irizar" listed IRIZAR U.K. LIMITED before IRIZAR S. COOP.
    rows = [
        row("95980020140005748979", "IRIZAR U.K. LIMITED"),
        row("95980020140005720558", "IRIZAR S. COOP"),
        row("959800QF3LKEYZ7XWT49", "IRIZAR E-MOBILITY, SL"),
        row("4469000001C7J3HW9U95", "IRIZAR MEXICO SA DE CV"),
    ]
    assert rank_register_matches("Irizar", rows)[0]["name"] == "IRIZAR S. COOP"


def test_accents_and_legal_forms_do_not_hide_the_exact_company() -> None:
    rows = [
        row("894500Q8RMG19EQCTW75", "El Corte Inglés - Grandes Armazéns, SA"),
        row("95980020140005327223", "VIAJES EL CORTE INGLES SA"),
        row("95980020140005374753", "EL CORTE INGLES SA"),
    ]
    assert rank_register_matches("El Corte Ingles", rows)[0]["lei"] == "95980020140005374753"


def test_an_active_registration_ranks_before_a_lapsed_one_of_the_same_name() -> None:
    rows = [row("A" * 20, "REPSOL SA", status="LAPSED"), row("B" * 20, "REPSOL SA")]
    assert rank_register_matches("Repsol", rows)[0]["lei"] == "B" * 20
