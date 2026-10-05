"""FR-102: every name GLEIF publishes becomes a typed, evidence-backed alias."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest
from nodetrust_sources.gleif import extract_structured_gleif

RECORDS = Path(__file__).resolve().parents[1] / "fixtures/corpus/gleif/records"


def _extract(name: str) -> tuple[dict[str, Any], bytes]:
    document = (RECORDS / f"{name}.json").read_bytes()
    return cast(dict[str, Any], extract_structured_gleif(document)), document


def _aliases(name: str) -> list[dict[str, Any]]:
    extracted, _ = _extract(name)
    return cast(list[dict[str, Any]], extracted["aliases"])


def _by_type(aliases: list[dict[str, Any]], alias_type: str) -> list[dict[str, Any]]:
    return [alias for alias in aliases if alias["alias_type"] == alias_type]


def test_a_previous_legal_name_is_a_former_name_not_a_trade_name() -> None:
    """BEH-039's former-name case. `003` typed every otherNames entry as a trade name."""

    aliases = _aliases("former-name")
    former = _by_type(aliases, "former_name")
    assert former, "PREVIOUS_LEGAL_NAME must become a former_name alias"
    assert {alias["text"] for alias in former} == {"Apple Computer, Inc."}
    assert not any(alias["text"] == "Apple Computer, Inc." for alias in _by_type(aliases, "trade_name"))


def test_a_trading_name_is_a_trade_name() -> None:
    trade = _by_type(_aliases("trade-name"), "trade_name")
    assert [alias["text"] for alias in trade] == ["GRZEGORZ GUDER"]


def test_an_alternative_language_legal_name_is_a_local_language_alias() -> None:
    local = _by_type(_aliases("alt-language"), "local_language")
    assert local, "ALTERNATIVE_LANGUAGE_LEGAL_NAME must become a local_language alias"
    assert local[0]["language"] == "en"


def test_transliterated_names_are_transliteration_aliases() -> None:
    translit = _by_type(_aliases("transliterated"), "transliteration")
    assert translit, "transliteratedOtherNames must be extracted at all"
    assert all(alias["text"].strip() for alias in translit)


def test_script_is_detected_rather_than_assumed_to_be_latin() -> None:
    """A Cyrillic legal name stored as `Latn` makes script metadata a lie."""

    aliases = _aliases("alt-language")
    legal = _by_type(aliases, "legal_name")[0]
    assert legal["script"] == "Cyrl", f"expected Cyrl for {legal['text']!r}, got {legal['script']!r}"
    english = _by_type(aliases, "local_language")[0]
    assert english["script"] == "Latn"


def test_every_alias_span_resolves_to_its_exact_bytes_in_the_retained_document() -> None:
    """ADR-0061. A span that does not resolve is not evidence."""

    for name in ("former-name", "trade-name", "alt-language", "transliterated"):
        extracted, document = _extract(name)
        for alias in cast(list[dict[str, Any]], extracted["aliases"]):
            span = cast(dict[str, int], alias["span"])
            retained = document[span["start"]:span["end"]].decode("utf-8")
            assert json.loads(retained) == alias["text"], (
                f"{name}: span for {alias['text']!r} does not resolve to its own bytes"
            )


def test_aliases_are_deterministic_across_repeated_extraction() -> None:
    first = _aliases("former-name")
    second = _aliases("former-name")
    assert first == second


def test_no_alias_is_emitted_twice() -> None:
    for name in ("former-name", "trade-name", "alt-language", "transliterated"):
        aliases = _aliases(name)
        identity = [(alias["text"], alias["alias_type"]) for alias in aliases]
        assert len(identity) == len(set(identity)), f"{name} emitted a duplicate alias"


@pytest.mark.parametrize("name", ["former-name", "trade-name", "alt-language", "transliterated"])
def test_every_alias_declares_a_four_letter_iso_15924_script(name: str) -> None:
    """The database CHECK is `^[A-Za-z]{4}$`; an alias that fails it cannot be committed."""

    for alias in _aliases(name):
        script = cast(str, alias["script"])
        assert len(script) == 4 and script.isalpha(), f"{alias['text']!r} has script {script!r}"
