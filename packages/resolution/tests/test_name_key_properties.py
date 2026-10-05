"""Properties of company-name comparison shared by target linking and register ranking."""

from hypothesis import given
from hypothesis import strategies as st
from nodetrust_resolution.mentions import name_key
from nodetrust_sources.gleif_seed import _rank_key

FORMS = [
    "SA", "S.A.", "S.A.U.", "SL", "S.L.", "S. Coop", "S.Coop.", "S. COOP. V.", "Sociedad Cooperativa",
    "SA de CV", "S.A. de C.V.", "S.A.B. de C.V.", "Inc.", "Ltd", "Limited", "PLC", "GmbH", "AG",
    "N.V.", "B.V.", "Corporation", "Sociedad Anónima", "Sociedad Limitada",
]
# Words that are not legal forms, so a stripped base name stays non-empty and unchanged.
WORDS = st.sampled_from(
    ["irizar", "repsol", "mercadona", "el", "corte", "ingles", "banco", "bilbao", "telefonica", "grupo"]
)
BASE = st.lists(WORDS, min_size=1, max_size=4).map(" ".join)


@given(base=BASE, forms=st.lists(st.sampled_from(FORMS), max_size=2), comma=st.booleans())
def test_a_legal_form_suffix_never_changes_the_name(base: str, forms: list[str], comma: bool) -> None:
    name = base.upper() + ("," if comma and forms else "") + "".join(" " + form for form in forms)
    assert name_key(name) == name_key(base) == base


@given(st.text(max_size=60))
def test_target_linking_and_register_ranking_compare_names_the_same_way(name: str) -> None:
    assert name_key(name) == _rank_key(name)


@given(st.text(max_size=60))
def test_name_key_is_idempotent(name: str) -> None:
    assert name_key(name_key(name)) == name_key(name)
