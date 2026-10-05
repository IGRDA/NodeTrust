"""FR-103: 25 curated roots reach ~300 companies by bounded Level-2 traversal."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

from nodetrust_sources.gleif import extract_structured_gleif, traverse_children

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/corpus/gleif"


def _page(name: str) -> bytes:
    return (FIXTURES / f"{name}.json").read_bytes()


def _fetcher(pages: Mapping[tuple[str, str, int], bytes]) -> tuple[Callable[[str, str, int], bytes | None], list[tuple[str, str, int]]]:
    calls: list[tuple[str, str, int]] = []

    def fetch(lei: str, relation: str, page: int) -> bytes | None:
        calls.append((lei, relation, page))
        return pages.get((lei, relation, page))

    return fetch, calls


def test_children_arrive_as_complete_records_needing_no_second_fetch() -> None:
    """The response embeds full LEI records, which halves the request count for the corpus."""

    fetch, calls = _fetcher({("ROOT", "direct-children", 1): _page("direct-children-single-page")})
    result = traverse_children("ROOT", fetch_page=fetch, relations=("direct-children",), depth=1, budget=50)

    assert len(result.records) == 3
    # One request per relation per page. No per-child fetch.
    assert calls == [("ROOT", "direct-children", 1)]
    for record in result.records:
        assert len(record.lei) == 20


def test_every_child_extracts_with_spans_resolving_in_its_own_retained_page() -> None:
    """The retained document is the verbatim page; a child's spans must point into that page."""

    fetch, _ = _fetcher({("ROOT", "direct-children", 1): _page("direct-children-single-page")})
    result = traverse_children("ROOT", fetch_page=fetch, relations=("direct-children",), depth=1, budget=50)

    for record in result.records:
        extracted = cast(dict[str, Any], extract_structured_gleif(record.document, record_pointer=record.pointer))
        aliases = cast(list[dict[str, Any]], extracted["aliases"])
        assert aliases
        for alias in aliases:
            span = cast(dict[str, int], alias["span"])
            retained = record.document[span["start"]:span["end"]].decode("utf-8")
            assert json.loads(retained) == alias["text"]


def test_paging_follows_links_next_until_exhausted() -> None:
    fetch, calls = _fetcher({
        ("ROOT", "ultimate-children", 1): _page("ultimate-children-paged-page1"),
        ("ROOT", "ultimate-children", 2): _page("ultimate-children-paged-page2"),
    })
    result = traverse_children("ROOT", fetch_page=fetch, relations=("ultimate-children",), depth=1, budget=4)

    assert [call[2] for call in calls] == [1, 2]
    assert len(result.records) == 4


def test_the_budget_bounds_the_traversal() -> None:
    """HSBC reports 465 ultimate children. The budget is what keeps corpus size predictable."""

    fetch, _ = _fetcher({
        ("ROOT", "ultimate-children", 1): _page("ultimate-children-paged-page1"),
        ("ROOT", "ultimate-children", 2): _page("ultimate-children-paged-page2"),
    })
    result = traverse_children("ROOT", fetch_page=fetch, relations=("ultimate-children",), depth=1, budget=2)
    assert len(result.records) == 2
    assert result.truncated is True


def test_an_empty_child_set_terminates_without_an_error() -> None:
    fetch, _ = _fetcher({("ROOT", "direct-children", 1): _page("direct-children-empty")})
    result = traverse_children("ROOT", fetch_page=fetch, relations=("direct-children",), depth=1, budget=50)
    assert result.records == ()
    assert result.truncated is False


def test_a_cycle_terminates_and_emits_each_entity_once() -> None:
    """A self-referencing register record must not loop for ever."""

    page = json.loads(_page("direct-children-single-page"))
    child_lei = cast(str, page["data"][0]["id"])
    # The child claims the root as *its* child: a two-node cycle.
    cyclic = {"meta": page["meta"], "links": {"first": "x", "last": "x"}, "data": [page["data"][0]]}
    encoded = json.dumps(cyclic).encode("utf-8")
    fetch, calls = _fetcher({
        ("ROOT", "direct-children", 1): _page("direct-children-single-page"),
        (child_lei, "direct-children", 1): encoded,
    })
    result = traverse_children("ROOT", fetch_page=fetch, relations=("direct-children",), depth=2, budget=50)

    leis = [record.lei for record in result.records]
    assert len(leis) == len(set(leis)), "a cycle must not emit an entity twice"
    assert len(calls) < 20, "a cycle must terminate rather than fetch for ever"


def test_a_failed_page_does_not_abort_the_root() -> None:
    fetch, _ = _fetcher({("ROOT", "ultimate-children", 1): _page("ultimate-children-paged-page1")})
    # `direct-children` returns nothing at all; `ultimate-children` still yields its records.
    result = traverse_children(
        "ROOT", fetch_page=fetch, relations=("direct-children", "ultimate-children"), depth=1, budget=50
    )
    assert len(result.records) == 2


def test_traversal_is_deterministic() -> None:
    pages = {("ROOT", "direct-children", 1): _page("direct-children-single-page")}
    fetch_a, _ = _fetcher(pages)
    fetch_b, _ = _fetcher(pages)
    first = traverse_children("ROOT", fetch_page=fetch_a, relations=("direct-children",), depth=1, budget=50)
    second = traverse_children("ROOT", fetch_page=fetch_b, relations=("direct-children",), depth=1, budget=50)
    assert [r.lei for r in first.records] == [r.lei for r in second.records]
    assert [r.pointer for r in first.records] == [r.pointer for r in second.records]
