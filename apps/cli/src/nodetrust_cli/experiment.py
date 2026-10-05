"""Pure experiment-diff attribution policy for operator output."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def diff_experiments(
    *, left_run: Mapping[str, object], right_run: Mapping[str, object]
) -> dict[str, object]:
    left, right = left_run.get("config"), right_run.get("config")
    if not isinstance(left, Mapping) or not isinstance(right, Mapping):
        raise ValueError("runs require config")
    axes = [key for key in left if left.get(key) != right.get(key)] + [
        key for key in right if key not in left
    ]
    deltas = []
    lm, rm = left_run.get("metrics"), right_run.get("metrics")
    if isinstance(lm, Sequence) and isinstance(rm, Sequence):
        for before, after in zip(lm, rm, strict=True):
            if isinstance(before, Mapping) and isinstance(after, Mapping):
                deltas.append(
                    {
                        "tier": before.get("tier"),
                        "metric_name": before.get("metric_name"),
                        "before": before.get("value"),
                        "after": after.get("value"),
                        "delta": round(
                            float(after.get("value", 0)) - float(before.get("value", 0)), 10
                        ),
                    }
                )
    if len(axes) == 1:
        return {
            "changed_axes": axes,
            "metric_deltas": deltas,
            "attribution": {"axis": axes[0], "status": "attributed"},
            "attribution_refused": False,
        }
    return {
        "changed_axes": axes,
        "metric_deltas": deltas,
        "attribution": None,
        "attribution_refused": True,
        "refusal_reason": "multiple_axes_changed",
        "refusal_message": "multiple axes changed: " + ", ".join(axes),
    }
