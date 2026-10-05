"""Public CLI-harness configuration and accounting contract for T155."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

import nodetrust_models
import pytest


def test_t155_cli_roster_requires_the_three_adr_0044_runtime_arms() -> None:
    report = _compile(
        assignments=[
            _assignment("codex", provider="openai", model="gpt-runtime"),
            _assignment("claude-code", provider="anthropic", model="claude-runtime"),
            _assignment("opencode", provider="mistral", model="mistral-runtime"),
        ],
        accounting=[],
    )

    configurations = _by_harness(report["configurations"])
    assert set(configurations) == {"codex", "claude-code", "opencode"}
    assert configurations["codex"]["provider"] == "openai"
    assert configurations["claude-code"]["provider"] == "anthropic"
    assert configurations["opencode"]["provider"] == "mistral"
    assert all(configuration["model"] for configuration in configurations.values())


def test_t155_accounting_is_keyed_to_the_explicit_harness_provider_and_model() -> None:
    report = _compile(
        assignments=[
            _assignment("opencode", provider="mistral", model="mistral-runtime")
        ],
        accounting=[
            {
                "run_id": "run-1",
                "harness": "opencode",
                "provider": "mistral",
                "model": "mistral-runtime",
                "input_tokens": 120,
                "output_tokens": 30,
                "latency_ms": 450,
                "cost_usd": "0.0123",
            }
        ],
    )

    assert report["accounting"] == [
        {
            "run_id": "run-1",
            "harness": "opencode",
            "provider": "mistral",
            "model": "mistral-runtime",
            "input_tokens": 120,
            "output_tokens": 30,
            "latency_ms": 450,
            "cost_usd": "0.0123",
        }
    ]


@pytest.mark.parametrize(
    "assignment",
    [
        {"harness": "codex", "provider": "openai", "model": ""},
        {"harness": "codex", "provider": "", "model": "gpt-runtime"},
        {"harness": "codex", "model": "gpt-runtime"},
        {"harness": "codex", "provider": "openai"},
    ],
)
def test_t155_missing_explicit_provider_or_model_is_rejected(
    assignment: Mapping[str, object],
) -> None:
    with pytest.raises(ValueError, match="provider.*model|model.*provider"):
        _compile(assignments=[assignment], accounting=[])


def test_t155_implicit_or_declared_provider_fallback_is_rejected() -> None:
    with pytest.raises(ValueError, match="fallback"):
        _compile(
            assignments=[
                {
                    **_assignment("opencode", provider="mistral", model="mistral-runtime"),
                    "fallback_provider": "deepseek",
                    "fallback_model": "deepseek-runtime",
                }
            ],
            accounting=[],
        )


def _compile(
    *,
    assignments: Sequence[Mapping[str, object]],
    accounting: Sequence[Mapping[str, object]],
) -> Mapping[str, object]:
    compiler = getattr(nodetrust_models, "compile_cli_harness_configs", None)
    assert callable(compiler), "T155 requires public CLI-harness configuration compilation"
    report = compiler(assignments=assignments, accounting=accounting)
    assert isinstance(report, Mapping)
    return cast(Mapping[str, object], report)


def _assignment(harness: str, *, provider: str, model: str) -> dict[str, str]:
    return {"harness": harness, "provider": provider, "model": model}


def _by_harness(raw_configurations: object) -> dict[str, Mapping[str, object]]:
    assert isinstance(raw_configurations, Sequence)
    configurations: dict[str, Mapping[str, object]] = {}
    for raw_configuration in raw_configurations:
        assert isinstance(raw_configuration, Mapping)
        harness = raw_configuration.get("harness")
        assert isinstance(harness, str)
        configurations[harness] = cast(Mapping[str, object], raw_configuration)
    return configurations
