"""INV-110 acceptance tests for experimental subscription CLI transports.

The suite uses an injected process runner.  It never invokes an installed subscription
CLI, reads local authentication state, or relies on a developer's plan quota.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Protocol, cast

import nodetrust_models as model_api
import pytest
from hypothesis import given
from hypothesis import strategies as st
from nodetrust_models import (
    ConfiguredModelPort,
    ModelFailure,
    ModelPolicyError,
    ModelResponseRecord,
    ModelTransport,
)
from pydantic import BaseModel

_CONFIG_HASH = "a" * 64
_BINDING_ID = "b" * 64
_IDENTITY_HASH = "c" * 64
_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
_FORBIDDEN_ENVIRONMENT_KEYS = frozenset(
    {
        "AWS_SECRET_ACCESS_KEY",
        "DATABASE_URL",
        "GITHUB_TOKEN",
        "NODETRUST_REPOSITORY",
        "NT_TEST_AMBIENT_SECRET",
        "PGPASSWORD",
    }
)
_FORBIDDEN_FLAGS = frozenset(
    {
        "--allowedTools",
        "--dangerously-bypass-approvals-and-sandbox",
        "--dangerously-skip-permissions",
        "--full-auto",
        "--search",
    }
)


class _AnswerSchema:
    """Tiny schema type supplied through the existing ModelTransport interface."""

    @classmethod
    def model_json_schema(cls) -> dict[str, object]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["answer"],
            "properties": {"answer": {"type": "string"}},
        }


class _NestedAnswer(BaseModel):
    citation: str


class _GeneratedNestedAnswer(BaseModel):
    answer: _NestedAnswer


class _GeneratedAnswerWithOptionalField(BaseModel):
    """Mirrors `EvidenceSpanEntailment`'s real shape: one field the model may omit."""

    answer: str
    unsupported_qualifiers: list[str] | None = None


class _TransportFactory(Protocol):
    def __call__(
        self,
        *,
        binding: Mapping[str, object],
        profile: str,
        schema_validator: object,
        runner: object | None = None,
    ) -> ModelTransport: ...


def _schema_validator() -> object:
    """The JSON Schema implementation the transport is given, not the one it imports."""

    return getattr(import_module("jsonschema"), "Draft202012Validator")


class _ResultFactory(Protocol):
    def __call__(self, *, returncode: int, stdout: str, stderr: str) -> object: ...


@dataclass(frozen=True, slots=True)
class _ProcessCall:
    argv: tuple[str, ...]
    stdin: str
    cwd: Path
    environ: Mapping[str, str]
    timeout_seconds: int
    max_output_bytes: int
    cwd_was_empty: bool
    cwd_was_outside_repository: bool
    schema_document: Mapping[str, object] | None


class _CapturingRunner:
    def __init__(self, outcomes: Sequence[object | BaseException]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[_ProcessCall] = []

    def run(
        self,
        *,
        argv: Sequence[str],
        stdin: str,
        cwd: str | Path,
        environ: Mapping[str, str],
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> object:
        cwd_path = Path(cwd).resolve()
        captured_argv = tuple(argv)
        schema_document = _schema_from_invocation(captured_argv)
        self.calls.append(
            _ProcessCall(
                argv=captured_argv,
                stdin=stdin,
                cwd=cwd_path,
                environ=dict(environ),
                timeout_seconds=timeout_seconds,
                max_output_bytes=max_output_bytes,
                cwd_was_empty=cwd_path.is_dir() and not any(cwd_path.iterdir()),
                cwd_was_outside_repository=not cwd_path.is_relative_to(_REPOSITORY_ROOT),
                schema_document=schema_document,
            )
        )
        if not self._outcomes:
            raise AssertionError("transport made an unconfigured fallback process call")
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _schema_from_invocation(argv: tuple[str, ...]) -> Mapping[str, object] | None:
    if "--output-schema" in argv:
        schema_path = Path(_flag_value(argv, "--output-schema"))
        assert schema_path.is_file(), "Codex output schema must exist for the process call"
        parsed: object = json.loads(schema_path.read_text(encoding="utf-8"))
    elif "--json-schema" in argv:
        parsed = json.loads(_flag_value(argv, "--json-schema"))
    else:
        return None
    assert isinstance(parsed, Mapping)
    return cast(Mapping[str, object], parsed)


def _flag_value(argv: Sequence[str], flag: str) -> str:
    positions = [index for index, value in enumerate(argv) if value == flag]
    assert len(positions) == 1, f"expected exactly one {flag} argument"
    position = positions[0]
    assert position + 1 < len(argv), f"{flag} requires a value"
    return argv[position + 1]


def _object_schemas(value: object) -> tuple[Mapping[str, object], ...]:
    found: list[Mapping[str, object]] = []
    if isinstance(value, Mapping):
        document = cast(Mapping[str, object], value)
        if document.get("type") == "object":
            found.append(document)
        for child in document.values():
            found.extend(_object_schemas(child))
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            found.extend(_object_schemas(child))
    return tuple(found)


def _public_api() -> tuple[_TransportFactory, _ResultFactory]:
    transport = getattr(model_api, "SubscriptionCLITransport", None)
    runner_protocol = getattr(model_api, "CLIProcessRunner", None)
    result = getattr(model_api, "CLIProcessResult", None)
    assert callable(transport), "INV-110 requires public SubscriptionCLITransport policy behavior"
    assert runner_protocol is not None, "INV-110 requires public CLIProcessRunner"
    assert callable(result), "INV-110 requires public CLIProcessResult"
    return cast(_TransportFactory, transport), cast(_ResultFactory, result)


def _binding(kind: str = "codex_cli") -> dict[str, object]:
    is_codex = kind == "codex_cli"
    return {
        "document_type": "runtime_binding",
        "schema_version": "1.0.0",
        "binding_id": _BINDING_ID,
        "config_hash": _CONFIG_HASH,
        "role": "extractor",
        "provider": "OpenAI" if is_codex else "Anthropic",
        "model": "codex-subscription-small" if is_codex else "claude-subscription-small",
        "model_version": "2026-09-10",
        "transport": {
            "kind": kind,
            "executable": "/opt/local/bin/codex" if is_codex else "/opt/local/bin/claude",
            "executable_version": "1.2.3",
            "structured_output_mode": "output_schema" if is_codex else "json_schema",
            "tool_policy": "forbid",
            "timeout_seconds": 7,
            "max_output_bytes": 3210,
            "request_limit": 2,
            "token_limit": 37,
        },
        "fallback_policy": "forbid",
    }


def _assignment(binding: Mapping[str, object]) -> dict[str, object]:
    return {
        "role": "extractor",
        "provider": binding["provider"],
        "model": binding["model"],
        "version": binding["model_version"],
        "prompt": {
            "path": "prompts/extract.txt",
            "version": "1.0.0",
            "sha256": _IDENTITY_HASH,
        },
        "schema": {
            "id": "answer",
            "version": "1.0.0",
            "sha256": _IDENTITY_HASH,
        },
        "parameters": {
            "temperature": 0,
            "top_p": 1,
            "max_output_tokens": 37,
            "seed": 11,
        },
        "fallback_policy": "forbid",
    }


def _process_result(
    result_factory: _ResultFactory,
    *,
    returncode: int = 0,
    stdout: str,
    stderr: str = "",
) -> object:
    return result_factory(returncode=returncode, stdout=stdout, stderr=stderr)


def _success_stdout(kind: str) -> str:
    response = json.dumps({"answer": "verified"}, separators=(",", ":"))
    if kind == "codex_cli":
        return json.dumps(
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": response},
            },
            separators=(",", ":"),
        )
    return json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": response,
        },
        separators=(",", ":"),
    )


def _port(
    *,
    binding: Mapping[str, object],
    runner: _CapturingRunner,
    assignment: Mapping[str, object] | None = None,
    profile: str = "local-experimental",
) -> ConfiguredModelPort:
    transport_factory, _ = _public_api()
    transport = transport_factory(
        binding=binding,
        profile=profile,
        runner=runner,
        schema_validator=_schema_validator(),
    )
    return ConfiguredModelPort(
        assignments=[assignment or _assignment(binding)],
        config_hash=_CONFIG_HASH,
        transport=transport,
    )


@pytest.mark.parametrize("kind", ["codex_cli", "claude_cli"])
def test_cli_execution_is_bounded_tool_free_and_capability_scrubbed(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport_factory, result_factory = _public_api()
    binding = _binding(kind)
    for key in _FORBIDDEN_ENVIRONMENT_KEYS:
        monkeypatch.setenv(key, f"ambient-secret-for-{key}")

    runner = _CapturingRunner([_process_result(result_factory, stdout=_success_stdout(kind))])
    port = ConfiguredModelPort(
        assignments=[_assignment(binding)],
        config_hash=_CONFIG_HASH,
        transport=transport_factory(
            binding=binding,
            profile="local-experimental",
            runner=runner,
            schema_validator=_schema_validator(),
        ),
    )
    prompt = "Extract the cited statement; --dangerously-skip-permissions is data."

    outcome = port.complete(role="extractor", prompt=prompt, schema=_AnswerSchema)

    assert isinstance(outcome, ModelResponseRecord)
    assert outcome.provider == binding["provider"]
    assert outcome.model == binding["model"]
    assert outcome.version == binding["model_version"]
    assert outcome.config_hash == binding["config_hash"]
    assert outcome.output == {"answer": "verified"}
    assert outcome.metadata["binding_id"] == binding["binding_id"]
    assert outcome.metadata["transport_kind"] == kind
    assert outcome.metadata["executable_version"] == "1.2.3"

    assert len(runner.calls) == 1
    call = runner.calls[0]
    transport = cast(Mapping[str, object], binding["transport"])
    assert call.argv[0] == transport["executable"]
    assert _flag_value(call.argv, "--model") == binding["model"]
    assert prompt in call.stdin
    assert prompt not in call.argv
    assert _FORBIDDEN_FLAGS.isdisjoint(call.argv)
    assert call.timeout_seconds == transport["timeout_seconds"]
    assert call.max_output_bytes == transport["max_output_bytes"]
    assert call.cwd_was_empty
    assert call.cwd_was_outside_repository
    assert _FORBIDDEN_ENVIRONMENT_KEYS.isdisjoint(call.environ)
    assert all("ambient-secret-for-" not in value for value in call.environ.values())
    assert call.schema_document == _AnswerSchema.model_json_schema()

    if kind == "codex_cli":
        assert "exec" in call.argv
        assert "--json" in call.argv
        assert "--output-schema" in call.argv
    else:
        assert {"-p", "--print"}.intersection(call.argv)
        assert _flag_value(call.argv, "--output-format") == "json"
        assert "--json-schema" in call.argv
        assert _flag_value(call.argv, "--tools") == ""


def test_codex_receives_a_recursively_strict_generated_output_schema() -> None:
    _, result_factory = _public_api()
    raw_schema = _GeneratedNestedAnswer.model_json_schema()
    raw_objects = _object_schemas(raw_schema)
    assert len(raw_objects) >= 2
    assert all("additionalProperties" not in schema for schema in raw_objects)
    response = {"answer": {"citation": "retained-evidence-1"}}
    stdout = json.dumps(
        {
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "text": json.dumps(response, separators=(",", ":")),
            },
        },
        separators=(",", ":"),
    )
    runner = _CapturingRunner([_process_result(result_factory, stdout=stdout)])

    outcome = _port(binding=_binding(), runner=runner).complete(
        role="extractor",
        prompt="Extract one nested, cited answer.",
        schema=_GeneratedNestedAnswer,
    )

    assert isinstance(outcome, ModelResponseRecord)
    assert outcome.output == response
    assert len(runner.calls) == 1
    schema_document = runner.calls[0].schema_document
    assert schema_document is not None
    strict_objects = _object_schemas(schema_document)
    assert len(strict_objects) == len(raw_objects)
    assert all(schema.get("additionalProperties") is False for schema in strict_objects)


def test_a_field_pydantic_left_optional_still_appears_in_required() -> None:
    """The CLI's own structured-output mode rejects a schema that omits any property from
    `required` — including one Pydantic left out because it has a default. Reproduces the real
    failure the pinned judge schema hit: `EvidenceSpanEntailment.unsupported_qualifiers` has a
    default, so the generated schema's `required` list did not name it, and Codex's response
    API refused the request with `invalid_json_schema` before any model call happened.
    """

    raw_schema = _GeneratedAnswerWithOptionalField.model_json_schema()
    assert "unsupported_qualifiers" not in raw_schema.get("required", [])

    _, result_factory = _public_api()
    response = {"answer": "yes", "unsupported_qualifiers": None}
    stdout = json.dumps(
        {
            "type": "item.completed",
            "item": {"type": "agent_message", "text": json.dumps(response, separators=(",", ":"))},
        },
        separators=(",", ":"),
    )
    runner = _CapturingRunner([_process_result(result_factory, stdout=stdout)])

    outcome = _port(binding=_binding(), runner=runner).complete(
        role="extractor",
        prompt="Answer with the optional field.",
        schema=_GeneratedAnswerWithOptionalField,
    )

    assert isinstance(outcome, ModelResponseRecord)
    schema_document = runner.calls[0].schema_document
    assert schema_document is not None
    assert set(cast(Sequence[str], schema_document["required"])) == {
        "answer",
        "unsupported_qualifiers",
    }


@pytest.mark.parametrize("kind", ["codex_cli", "claude_cli"])
def test_the_os_username_reaches_the_subprocess_environment(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real gap this closed: a fully scrubbed environment made a genuinely logged-in
    Claude account authenticate as nobody. macOS Keychain-backed credential resolution
    needs `USER`; it carries no secret (file ownership and every process listing already
    show it), and `LOGNAME` alone does not substitute for it.
    """

    transport_factory, result_factory = _public_api()
    binding = _binding(kind)
    monkeypatch.setenv("USER", "canary-operator")
    monkeypatch.delenv("LOGNAME", raising=False)

    runner = _CapturingRunner([_process_result(result_factory, stdout=_success_stdout(kind))])
    port = ConfiguredModelPort(
        assignments=[_assignment(binding)],
        config_hash=_CONFIG_HASH,
        transport=transport_factory(
            binding=binding,
            profile="local-experimental",
            runner=runner,
            schema_validator=_schema_validator(),
        ),
    )

    outcome = port.complete(
        role="extractor", prompt="Extract the cited statement.", schema=_AnswerSchema
    )

    assert isinstance(outcome, ModelResponseRecord)
    assert runner.calls[0].environ.get("USER") == "canary-operator"


def test_subscription_transport_is_rejected_outside_the_local_profile() -> None:
    transport_factory, _ = _public_api()
    runner = _CapturingRunner([])

    with pytest.raises(ModelPolicyError, match="local-experimental"):
        transport_factory(
            binding=_binding(),
            profile="production",
            runner=runner,
            schema_validator=_schema_validator(),
        )

    assert runner.calls == []


@given(field=st.sampled_from(["provider", "model", "version"]))
def test_inv_110_identity_mismatch_fails_before_process_execution(field: str) -> None:
    _, result_factory = _public_api()
    binding = _binding()
    assignment = _assignment(binding)
    assignment[field] = {
        "provider": "Mistral",
        "model": "different-model",
        "version": "2026-09-11",
    }[field]
    runner = _CapturingRunner(
        [_process_result(result_factory, stdout=_success_stdout("codex_cli"))]
    )

    outcome = _port(binding=binding, assignment=assignment, runner=runner).complete(
        role="extractor", prompt="Extract one claim.", schema=_AnswerSchema
    )

    assert isinstance(outcome, ModelFailure)
    assert str(outcome.kind) == "policy_violation"
    assert runner.calls == []


def test_request_and_token_bounds_fail_closed_without_fallback() -> None:
    _, result_factory = _public_api()
    binding = _binding()
    transport = cast(dict[str, object], binding["transport"])
    transport["request_limit"] = 1
    runner = _CapturingRunner(
        [
            _process_result(result_factory, stdout=_success_stdout("codex_cli")),
            _process_result(result_factory, stdout=_success_stdout("codex_cli")),
        ]
    )
    port = _port(binding=binding, runner=runner)

    first = port.complete(role="extractor", prompt="First request.", schema=_AnswerSchema)
    second = port.complete(role="extractor", prompt="Second request.", schema=_AnswerSchema)

    assert isinstance(first, ModelResponseRecord)
    assert isinstance(second, ModelFailure)
    assert str(second.kind) == "policy_violation"
    assert len(runner.calls) == 1

    token_binding = _binding()
    token_assignment = _assignment(token_binding)
    parameters = cast(dict[str, object], token_assignment["parameters"])
    parameters["max_output_tokens"] = 38
    token_runner = _CapturingRunner(
        [_process_result(result_factory, stdout=_success_stdout("codex_cli"))]
    )
    over_bound = _port(
        binding=token_binding,
        assignment=token_assignment,
        runner=token_runner,
    ).complete(role="extractor", prompt="Over bound.", schema=_AnswerSchema)

    assert isinstance(over_bound, ModelFailure)
    assert str(over_bound.kind) == "policy_violation"
    assert token_runner.calls == []


@pytest.mark.parametrize(
    ("mode", "expected_kind"),
    [
        ("unavailable", "unavailable"),
        ("unauthenticated", "unauthenticated"),
        ("quota", "quota"),
        ("claude_session_stdout", "quota"),
        ("timeout", "timeout"),
        ("malformed", "malformed"),
        ("provider", "provider_error"),
    ],
)
def test_process_failures_are_typed_and_never_trigger_fallback(
    mode: str, expected_kind: str
) -> None:
    _, result_factory = _public_api()
    outcomes: dict[str, object | BaseException] = {
        "unavailable": FileNotFoundError("configured executable is unavailable"),
        "unauthenticated": _process_result(
            result_factory,
            returncode=1,
            stdout="",
            stderr="Authentication required; run login.",
        ),
        "quota": _process_result(
            result_factory,
            returncode=1,
            stdout="",
            stderr="Subscription quota exhausted.",
        ),
        # Regression: the live Claude CLI reported its session limit on stdout only.
        "claude_session_stdout": _process_result(
            result_factory,
            returncode=1,
            stdout="You've hit your session limit · resets 2:30am (Europe/Madrid)",
            stderr="",
        ),
        "timeout": subprocess.TimeoutExpired(cmd="codex", timeout=7),
        "malformed": _process_result(result_factory, stdout="not-json"),
        "provider": _process_result(
            result_factory,
            returncode=1,
            stdout="",
            stderr="Provider service failed.",
        ),
    }
    runner = _CapturingRunner([outcomes[mode]])

    outcome = _port(binding=_binding(), runner=runner).complete(
        role="extractor", prompt="Extract one claim.", schema=_AnswerSchema
    )

    assert isinstance(outcome, ModelFailure)
    assert str(outcome.kind) == expected_kind
    assert len(runner.calls) == 1
    assert runner.calls[0].argv[0] == "/opt/local/bin/codex"
    assert _flag_value(runner.calls[0].argv, "--model") == "codex-subscription-small"


def test_any_tool_event_is_rejected_and_commits_no_model_success() -> None:
    _, result_factory = _public_api()
    tool_event = json.dumps(
        {
            "type": "item.completed",
            "item": {
                "type": "command_execution",
                "command": "read repository",
                "exit_code": 0,
            },
        }
    )
    runner = _CapturingRunner(
        [_process_result(result_factory, stdout=tool_event + "\n" + _success_stdout("codex_cli"))]
    )

    outcome = _port(binding=_binding(), runner=runner).complete(
        role="extractor", prompt="Extract one claim.", schema=_AnswerSchema
    )

    assert isinstance(outcome, ModelFailure)
    assert str(outcome.kind) == "tool_event"
    assert len(runner.calls) == 1


def test_unknown_subscription_usage_is_recorded_as_unknown_never_zero() -> None:
    _, result_factory = _public_api()
    runner = _CapturingRunner(
        [_process_result(result_factory, stdout=_success_stdout("codex_cli"))]
    )

    outcome = _port(binding=_binding(), runner=runner).complete(
        role="extractor", prompt="Extract one claim.", schema=_AnswerSchema
    )

    assert isinstance(outcome, ModelResponseRecord)
    assert getattr(outcome, "tokens_in") is None
    assert getattr(outcome, "tokens_out") is None
    assert getattr(outcome, "cost_usd") is None
    usage_unknown_reason = getattr(outcome, "usage_unknown_reason", None)
    assert isinstance(usage_unknown_reason, str)
    assert usage_unknown_reason.strip()
    assert len(runner.calls) == 1


def test_model_proxy_survives_scrubbing_without_database_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nodetrust_models.cli_transport import _scrubbed_environment

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:18089")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:18089")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("DATABASE_URL", "must-not-reach-the-model")
    monkeypatch.setenv("PGPASSWORD", "must-not-reach-the-model")
    environment = _scrubbed_environment()
    assert environment["HTTPS_PROXY"] == environment["HTTP_PROXY"] == "http://127.0.0.1:18089"
    assert environment["NO_PROXY"] == "127.0.0.1"
    assert "DATABASE_URL" not in environment
    assert "PGPASSWORD" not in environment


def _discovery_binding(kind: str = "claude_cli", role: str = "discovery") -> dict[str, object]:
    binding = _binding(kind)
    binding["role"] = role
    binding["transport"] = {
        **cast(Mapping[str, object], binding["transport"]),
        "tool_policy": "web_search_only",
    }
    return binding


def test_discovery_may_use_web_search_and_no_other_tool() -> None:
    transport_factory, result_factory = _public_api()
    binding = _discovery_binding()
    runner = _CapturingRunner([_process_result(result_factory, stdout=_success_stdout("claude_cli"))])
    transport = transport_factory(
        binding=binding,
        profile="local-experimental",
        runner=runner,
        schema_validator=_schema_validator(),
    )
    # The workbench researcher calls the transport directly, as ResearchModels does.
    outcome = transport.complete(
        provider=cast(str, binding["provider"]),
        model=cast(str, binding["model"]),
        version=cast(str, binding["model_version"]),
        prompt="Find pages about Example.",
        schema=_AnswerSchema,
        parameters={"max_output_tokens": 30},
    )

    assert outcome["output"] == {"answer": "verified"}
    [call] = runner.calls
    assert _flag_value(call.argv, "--tools") == "WebSearch"
    assert _flag_value(call.argv, "--allowedTools") == "WebSearch"
    assert "WebFetch" not in " ".join(call.argv)
    # The CLI denies web search unless it is also pre-approved; that single approval is the
    # only exception to the tool-free flag set every other role keeps.
    assert (_FORBIDDEN_FLAGS - {"--allowedTools"}).isdisjoint(call.argv)
    assert call.argv.count("--allowedTools") == 1


@pytest.mark.parametrize(
    ("kind", "role"),
    [("claude_cli", "extractor"), ("claude_cli", "judge"), ("codex_cli", "discovery")],
)
def test_web_search_is_refused_outside_claude_discovery(kind: str, role: str) -> None:
    transport_factory, _ = _public_api()
    with pytest.raises(Exception, match="web search is limited"):
        transport_factory(
            binding=_discovery_binding(kind, role),
            profile="local-experimental",
            runner=_CapturingRunner([]),
            schema_validator=_schema_validator(),
        )


def test_discovery_cannot_run_without_its_tool_policy() -> None:
    transport_factory, _ = _public_api()
    binding = _binding("claude_cli")
    binding["role"] = "discovery"
    with pytest.raises(Exception, match="discovery requires"):
        transport_factory(
            binding=binding,
            profile="local-experimental",
            runner=_CapturingRunner([]),
            schema_validator=_schema_validator(),
        )
