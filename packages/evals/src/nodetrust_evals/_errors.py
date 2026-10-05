"""Errors raised when public evaluation inputs violate their contract."""


class EvaluationContractError(ValueError):
    """Raised for malformed or boundary-violating evaluation data."""
