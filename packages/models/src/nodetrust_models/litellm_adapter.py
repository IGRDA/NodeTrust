"""Thin lazy LiteLLM transport adapter; all product policy stays in the Model port."""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping
from time import perf_counter
from typing import Protocol, cast


class Completion(Protocol):
    def __call__(self, **kwargs: object) -> object: ...


class CostCalculator(Protocol):
    def __call__(self, *, completion_response: object) -> float: ...


class LiteLLMTransport:
    """Normalize LiteLLM's structured response without owning provider quirks."""

    def __init__(
        self,
        *,
        completion: Completion | None = None,
        cost_calculator: CostCalculator | None = None,
    ) -> None:
        self._completion = completion
        self._cost_calculator = cost_calculator

    def complete(
        self,
        *,
        provider: str,
        model: str,
        version: str,
        prompt: str,
        schema: type[object],
        parameters: Mapping[str, object],
        endpoint: str | None = None,
        credential: str | None = None,
    ) -> Mapping[str, object]:
        completion, cost_calculator = self._delegates()
        options = dict(parameters)
        max_tokens = options.pop("max_output_tokens")
        if endpoint is not None:
            options["base_url"] = endpoint
        if credential is not None:
            options["api_key"] = credential
        started = perf_counter()
        response = completion(
            model=f"{provider}/{model}",
            messages=[{"role": "user", "content": prompt}],
            response_format=schema,
            max_tokens=max_tokens,
            **options,
        )
        latency_ms = (perf_counter() - started) * 1000
        payload = _object_mapping(response, field_name="LiteLLM response")
        output = _structured_output(payload)
        usage = _object_mapping(payload.get("usage"), field_name="LiteLLM usage")
        return {
            "output": output,
            "usage": {
                "tokens_in": usage.get("prompt_tokens"),
                "tokens_out": usage.get("completion_tokens"),
                "cost_usd": cost_calculator(completion_response=response),
                "latency_ms": latency_ms,
            },
            "metadata": {
                "request_id": payload.get("id"),
                "response_model": payload.get("model"),
                "created": payload.get("created"),
                "system_fingerprint": payload.get("system_fingerprint"),
                "provider": provider,
                "requested_version": version,
            },
        }

    def _delegates(self) -> tuple[Completion, CostCalculator]:
        if self._completion is not None and self._cost_calculator is not None:
            return self._completion, self._cost_calculator
        module = importlib.import_module("litellm")
        completion = self._completion or cast(Completion, getattr(module, "completion"))
        cost_calculator = self._cost_calculator or cast(
            CostCalculator,
            getattr(module, "completion_cost"),
        )
        return completion, cost_calculator


def _object_mapping(value: object, *, field_name: str) -> Mapping[str, object]:
    if isinstance(value, Mapping):
        return cast(Mapping[str, object], value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump(mode="json")
        if isinstance(dumped, Mapping):
            return cast(Mapping[str, object], dumped)
    raise TypeError(f"{field_name} must be a mapping or model_dump-capable object")


def _structured_output(payload: Mapping[str, object]) -> Mapping[str, object]:
    choices = payload.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("LiteLLM structured completion must contain exactly one choice")
    choice = _object_mapping(choices[0], field_name="LiteLLM choice")
    message = _object_mapping(choice.get("message"), field_name="LiteLLM message")
    parsed = message.get("parsed")
    if parsed is not None:
        return _object_mapping(parsed, field_name="LiteLLM parsed response")
    content = message.get("content")
    if not isinstance(content, str):
        raise TypeError("LiteLLM structured response requires parsed data or JSON content")
    decoded = json.loads(content)
    if not isinstance(decoded, dict):
        raise TypeError("LiteLLM structured JSON response must be an object")
    return cast(dict[str, object], decoded)
