"""Properties of linking a claim's names to the analyst's research target."""

from copy import deepcopy

from hypothesis import assume, given
from hypothesis import strategies as st
from nodetrust_resolution import link_research_target
from nodetrust_resolution.mentions import _INITIALISM_SKIP, name_key

TARGET = "22222222-2222-4222-8222-222222222222"
WORD = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=3, max_size=9)
LEGAL_NAME = st.lists(WORD, min_size=1, max_size=5).map(lambda words: " ".join(words).upper() + " SA")


def initials_of(target_name: str) -> str:
    return "".join(word[0] for word in name_key(target_name).split() if word not in _INITIALISM_SKIP)


def claim(object_text: str) -> dict[str, object]:
    mention = {"kind": "mention", "entity_id": None, "mention_id": None, "script": None}
    return {
        "subject_ref": {**mention, "mention_text": "Jane Roe"},
        "predicate": "OFFICER_OF",
        "object_ref": {**mention, "mention_text": object_text},
    }


def linked(text: str, target_name: str) -> bool:
    ref = link_research_target(claim(text), TARGET, [target_name])["object_ref"]
    assert isinstance(ref, dict)
    return bool(ref["kind"] == "resolved")


@given(LEGAL_NAME)
def test_the_targets_own_name_links_in_any_case(target_name: str) -> None:
    base = target_name.removesuffix(" SA")
    assert linked(base.title(), target_name)
    assert linked(base.lower() + ", S.A.", target_name)


@given(LEGAL_NAME)
def test_initials_link_only_when_written_in_capitals_and_distinctive(target_name: str) -> None:
    initials = initials_of(target_name)
    distinctive = 3 <= len(initials) <= 8
    assert linked(initials.upper(), target_name) is distinctive
    assert not linked(initials.lower(), target_name)


@given(LEGAL_NAME, st.text(min_size=1, max_size=30))
def test_nothing_but_the_targets_names_links(target_name: str, other: str) -> None:
    base = name_key(target_name)
    initials = initials_of(target_name)
    assume(name_key(other) != base and other.replace(".", "").casefold() != initials)
    assert not linked(other, target_name)


@given(LEGAL_NAME)
def test_the_signed_claim_is_never_modified(target_name: str) -> None:
    original = claim(target_name)
    snapshot = deepcopy(original)
    link_research_target(original, TARGET, [target_name])
    assert original == snapshot
