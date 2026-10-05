"""Pure, deterministic SCREEN row outcomes and priorities (DOM-007)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

_OUTCOMES = frozenset({"resolved", "unresolved", "duplicate", "malformed"})
_ORDER = {"high": 0, "unknown": 1, "low": 2, "duplicate": 3, "invalid": 4}


def screen(rows: Sequence[Mapping[str, object]]) -> tuple[Mapping[str, object], ...]:
    """Return all rows with a stable priority; unknown is never downgraded to low."""

    rendered = tuple(_render_row(row) for row in rows)
    return tuple(
        sorted(rendered, key=lambda row: (_ORDER[str(row["priority"])], str(row["row_id"])))
    )


def _render_row(row: Mapping[str, object]) -> dict[str, object]:
    row_id = row.get("row_id")
    outcome = row.get("outcome")
    if not isinstance(row_id, str) or not row_id:
        raise ValueError("SCREEN row_id must be nonblank")
    if not isinstance(outcome, str) or outcome not in _OUTCOMES:
        raise ValueError("SCREEN outcome is unrecognised")
    result = dict(row)
    result["priority"] = _priority(outcome, row.get("exposure"))
    return result


def _priority(outcome: str, exposure: object) -> str:
    if outcome == "unresolved":
        return "unknown"
    if outcome == "duplicate":
        return "duplicate"
    if outcome == "malformed":
        return "invalid"
    if not isinstance(exposure, Mapping):
        return "unknown"
    upper = exposure.get("upper")
    if not isinstance(upper, int | float) or isinstance(upper, bool) or not 0.0 <= upper <= 1.0:
        return "unknown"
    return "high" if upper >= 0.5 else "low"
