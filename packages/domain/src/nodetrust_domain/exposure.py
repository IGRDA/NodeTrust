"""Pure, fail-closed interval exposure calculations (DOM-005)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

Edge = Mapping[str, object]


def _number(value: object, *, field: str) -> float:
    """Accept only a finite share in the closed ownership interval."""

    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(f"{field} must be a numeric share")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        raise ValueError(f"{field} must be a finite share in [0, 1]")
    return number


def _edge_bounds(edge: Edge) -> tuple[float, float] | None:
    """Return an evidenced interval, or ``None`` for an explicit unknown segment."""

    lower, upper = edge.get("lower"), edge.get("upper")
    if lower is None or upper is None:
        return None
    lower_number = _number(lower, field="lower")
    upper_number = _number(upper, field="upper")
    if lower_number > upper_number:
        raise ValueError("ownership lower bound cannot exceed upper bound")
    return lower_number, upper_number


def calculate_exposure(
    *,
    edges: Sequence[Edge],
    source: str,
    target: str,
    as_of: str,
    threshold: float = 0.5,
) -> dict[str, object]:
    """Compute an evidenced ownership interval without inventing certainty.

    Only ownership edges propagate this exposure. Unknown ownership shares and reachable
    cycles produce a first-class indeterminate result. ``as_of`` stays required here so
    callers cannot omit temporal context; the upstream read model selects valid edges.
    """

    del as_of
    threshold_value = _number(threshold, field="threshold")
    ownership_edges = tuple(edge for edge in edges if edge.get("predicate") == "OWNS")
    unknown_edge = next((edge for edge in ownership_edges if _edge_bounds(edge) is None), None)
    if unknown_edge is not None:
        lower = 0.0 if unknown_edge.get("lower") is None else _number(unknown_edge["lower"], field="lower")
        upper = 1.0 if unknown_edge.get("upper") is None else _number(unknown_edge["upper"], field="upper")
        return _indeterminate("missing_bounds", lower=lower, upper=upper)

    adjacency: dict[str, list[Edge]] = {}
    for edge in ownership_edges:
        adjacency.setdefault(str(edge.get("from")), []).append(edge)
    for candidates in adjacency.values():
        candidates.sort(key=lambda item: (str(item.get("to")), str(item.get("evidence_id"))))

    paths: list[tuple[Edge, ...]] = []
    cycle_detected = False

    def walk(node: str, visited: tuple[str, ...], hops: tuple[Edge, ...]) -> None:
        nonlocal cycle_detected
        if node == target:
            paths.append(hops)
            return
        for edge in adjacency.get(node, []):
            successor = str(edge.get("to"))
            if successor in visited:
                cycle_detected = True
                continue
            walk(successor, (*visited, successor), (*hops, edge))

    walk(source, (source,), ())
    if cycle_detected:
        return _indeterminate("cycle_detected", lower=0.0, upper=1.0)
    if not paths:
        return _indeterminate("no_path", lower=0.0, upper=0.0)

    path_ranges = tuple(_path_range(path) for path in paths)
    lower = min(1.0, sum(item[0] for item in path_ranges))
    upper = min(1.0, sum(item[1] for item in path_ranges))
    primary_path = paths[0]
    weakest = min(primary_path, key=_known_lower_bound)
    indeterminate = lower < threshold_value <= upper
    return {
        "status": "indeterminate" if indeterminate else "determinate",
        "lower": lower,
        "upper": upper,
        "paths": [[str(edge.get("evidence_id")) for edge in path] for path in paths],
        "weakest_hop": weakest.get("evidence_id"),
        "reason": "threshold_crossed" if indeterminate else None,
    }


def _path_range(path: tuple[Edge, ...]) -> tuple[float, float]:
    lower, upper = 1.0, 1.0
    for edge in path:
        bounds = _edge_bounds(edge)
        if bounds is None:  # Guarded before traversal; keeps this helper total.
            return 0.0, 1.0
        lower *= bounds[0]
        upper *= bounds[1]
    return lower, upper


def _known_lower_bound(edge: Edge) -> float:
    """Return a validated lower bound after the unknown-edge guard."""

    bounds = _edge_bounds(edge)
    if bounds is None:
        raise RuntimeError("unknown edge reached after exposure validation")
    return bounds[0]


def _indeterminate(reason: str, *, lower: float, upper: float) -> dict[str, object]:
    return {
        "status": "indeterminate",
        "lower": lower,
        "upper": upper,
        "paths": [],
        "weakest_hop": None,
        "reason": reason,
    }


def profile_exposure_summary(**kwargs: object) -> dict[str, object]:
    """Present the exact interval-safe result in PROFILE read models."""

    return calculate_exposure(**kwargs)  # type: ignore[arg-type]
