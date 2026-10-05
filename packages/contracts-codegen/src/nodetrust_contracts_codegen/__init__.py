"""Contract tooling boundary.

This package owns the JSON Schema implementation for the whole workspace (the MIL-1 dependency
lock pins `jsonschema` here and nowhere else). Anything that needs to validate a document
against a schema gets the capability from here rather than declaring its own dependency.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any


def schema_validator() -> Any:
    """The Draft 2020-12 validator factory.

    Returned rather than imported at module scope so that importing this package stays cheap
    for callers that only want the generator.
    """

    return getattr(import_module("jsonschema"), "Draft202012Validator")


__all__ = ["schema_validator"]
