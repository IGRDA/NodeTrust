"""Identifier shape and checksum validation shared across sources and resolution."""

from __future__ import annotations

import re


def is_valid_lei(value: str) -> bool:
    """ISO 17442 shape plus ISO/IEC 7064 MOD 97-10 check digits.

    The shape alone is not enough: Indian CIN numbers such as `U16003DL200PLC140650` match the
    character class exactly. OFAC's carrying field is labelled `Legal Entity Number` and also
    holds Dutch KVK numbers, so the checksum — not the field's label — decides.
    """

    if not re.fullmatch(r"[0-9A-Z]{18}[0-9]{2}", value or ""):
        return False
    return int("".join(str(int(character, 36)) for character in value)) % 97 == 1


__all__ = ["is_valid_lei"]
