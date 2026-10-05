"""Typed failures at the adjudication public boundary."""

from __future__ import annotations


class AdjudicationError(Exception):
    """Fail-closed rejection before the commit capability is invoked."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)
