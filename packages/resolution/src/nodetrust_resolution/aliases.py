"""Pinned, deterministic alias normalization used only for candidate retrieval."""

from __future__ import annotations

import unicodedata


def transliteration_key(*, text: str, language: str, script: str) -> str:
    """Return a stable Cyrillic key; other scripts preserve normalized text."""
    if not all(isinstance(value, str) and value.strip() for value in (text, language, script)):
        raise ValueError("alias text, language, and script must be nonblank")
    if script != "Cyrl":
        return " ".join(unicodedata.normalize("NFKC", text).split())
    table = {"А":"A","а":"a","О":"O","о":"o","Л":"L","л":"l","М":"M","м":"m","Ы":"y","ы":"y","К":"K","к":"k","С":"S","с":"s","И":"I","и":"i","Й":"y","й":"y","Г":"G","г":"g","Р":"R","р":"r","Н":"N","н":"n","Т":"T","т":"t","У":"U","у":"u","Е":"E","е":"e","Б":"B","б":"b","Ч":"Ch","ч":"ch","Х":"Kh","х":"kh","В":"V","в":"v","Д":"D","д":"d","П":"P","п":"p","Ф":"F","ф":"f","Я":"Ya","я":"ya","Ю":"Yu","ю":"yu","Ж":"Zh","ж":"zh","Ш":"Sh","ш":"sh","Щ":"Shch","щ":"shch","Ц":"Ts","ц":"ts","Э":"E","э":"e","Ь":"","ь":"","Ъ":"","ъ":""}
    return " ".join("".join(table.get(character, character) for character in text).split())
