"""Bounded local subscription-CLI transport for the experimental 006 profile."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Final, Protocol, cast

from .assignments import ModelPolicyError
from .recordings import ModelTransportFailure

_LOCAL_PROFILE: Final = "local-experimental"
_SHA256: Final = frozenset("0123456789abcdef")
_SAFE_ENVIRONMENT_KEYS: Final = frozenset(
    {
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "HOME",
        "LANG",
        "LC_ALL",
        "PATH",
        "SSL_CERT_DIR",
        "SSL_CERT_FILE",
        "TMPDIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        # Not a secret — the OS username is already visible via file ownership, `whoami`,
        # and every process listing. The Claude CLI's macOS Keychain-backed credential
        # lookup needs it to resolve the login session; without it a fully scrubbed
        # environment authenticates as nobody ("Not logged in - Please run /login") even
        # though the same account's `claude auth status` reports a valid subscription.
        # `LOGNAME` alone does not substitute for it (confirmed by direct comparison).
        "USER",
    }
)
_ROOT_FIELDS: Final = frozenset(
    {
        "document_type",
        "schema_version",
        "binding_id",
        "config_hash",
        "role",
        "provider",
        "model",
        "model_version",
        "transport",
        "fallback_policy",
    }
)
_TRANSPORT_FIELDS: Final = frozenset(
    {
        "kind",
        "executable",
        "executable_version",
        "structured_output_mode",
        "tool_policy",
        "timeout_seconds",
        "max_output_bytes",
        "request_limit",
        "token_limit",
    }
)


@dataclass(frozen=True, slots=True)
class CLIProcessResult:
    """Detached process result; no ambient process object crosses the transport."""

    returncode: int
    stdout: str
    stderr: str


class CLIProcessRunner(Protocol):
    """Externally replaceable process boundary used by tests and hardened launchers."""

    def run(
        self,
        *,
        argv: Sequence[str],
        stdin: str,
        cwd: str | Path,
        environ: Mapping[str, str],
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> object: ...


class _ValidationError(Protocol):
    path: Sequence[object]


class _Validator(Protocol):
    def iter_errors(self, instance: object) -> Sequence[_ValidationError]: ...


class _ValidatorFactory(Protocol):
    def __call__(self, schema: Mapping[str, object]) -> _Validator: ...

    def check_schema(self, schema: Mapping[str, object]) -> None: ...


# No JSON Schema implementation is imported here. Validating an arbitrary response schema is
# not model policy, and `packages/models` owns exactly one dependency (`litellm`) by the
# MIL-1 dependency lock. The capability is supplied by the caller, in the same spirit as the
# subprocess runner below: the mechanism is adopted, the policy stays here.


@dataclass(frozen=True, slots=True)
class _Binding:
    binding_id: str
    config_hash: str
    role: str
    provider: str
    model: str
    model_version: str
    kind: str
    executable: str
    executable_version: str
    structured_output_mode: str
    timeout_seconds: int
    max_output_bytes: int
    request_limit: int
    token_limit: int
    tool_policy: str = "forbid"


class _SubprocessRunner:
    """Minimal adopted subprocess mechanism; capability policy stays in the caller."""

    def run(
        self,
        *,
        argv: Sequence[str],
        stdin: str,
        cwd: str | Path,
        environ: Mapping[str, str],
        timeout_seconds: int,
        max_output_bytes: int,
    ) -> CLIProcessResult:
        completed = subprocess.run(
            tuple(argv),
            input=stdin,
            text=True,
            capture_output=True,
            cwd=cwd,
            env=dict(environ),
            timeout=timeout_seconds,
            check=False,
        )
        stdout_bytes = completed.stdout.encode("utf-8")
        stderr_bytes = completed.stderr.encode("utf-8")
        if len(stdout_bytes) + len(stderr_bytes) > max_output_bytes:
            raise ModelTransportFailure(
                "policy_violation",
                "subscription CLI output exceeded its configured byte bound",
            )
        return CLIProcessResult(
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )


class SubscriptionCLITransport:
    """Implement ModelTransport without acquiring source, repository, or database handles."""

    def __init__(
        self,
        *,
        binding: Mapping[str, object],
        profile: str,
        schema_validator: _ValidatorFactory,
        runner: object | None = None,
    ) -> None:
        if profile != _LOCAL_PROFILE:
            raise ModelPolicyError(
                "subscription CLI transport is restricted to local-experimental"
            )
        self._binding = _binding(binding)
        candidate = _SubprocessRunner() if runner is None else runner
        if not callable(getattr(candidate, "run", None)):
            raise TypeError("runner must implement run(...)")
        self._runner = cast(CLIProcessRunner, candidate)
        if not callable(getattr(schema_validator, "check_schema", None)):
            raise TypeError("schema_validator must implement check_schema(...)")
        self._schema_validator = schema_validator
        self._requests = 0

    @property
    def config_hash(self) -> str:
        return self._binding.config_hash

    @property
    def role(self) -> str:
        return self._binding.role

    def complete(
        self,
        *,
        provider: str,
        model: str,
        version: str,
        prompt: str,
        schema: type[object],
        parameters: Mapping[str, object],
    ) -> Mapping[str, object]:
        """Run the one bound executable once and normalize its schema-valid response."""

        binding = self._binding
        if (provider, model, version) != (
            binding.provider,
            binding.model,
            binding.model_version,
        ):
            raise ModelTransportFailure(
                "policy_violation",
                "runtime binding does not match the exact model assignment",
            )
        maximum = parameters.get("max_output_tokens")
        if isinstance(maximum, bool) or not isinstance(maximum, int):
            raise ModelTransportFailure(
                "policy_violation",
                "model assignment has no fixed output token bound",
            )
        if maximum > binding.token_limit:
            raise ModelTransportFailure(
                "policy_violation",
                "model assignment exceeds the runtime binding token limit",
            )
        if self._requests >= binding.request_limit:
            raise ModelTransportFailure(
                "policy_violation",
                "runtime binding request limit is exhausted",
            )
        if not isinstance(prompt, str) or not prompt.strip():
            raise ModelTransportFailure("policy_violation", "prompt must be nonblank")
        schema_document = _response_schema(schema, validator=self._schema_validator)
        self._requests += 1

        with (
            tempfile.TemporaryDirectory(prefix="nodetrust-model-work-") as work_root,
            tempfile.TemporaryDirectory(prefix="nodetrust-model-control-") as control_root,
        ):
            cwd = Path(work_root)
            control = Path(control_root)
            argv = _command(
                binding,
                cwd=cwd,
                control=control,
                schema_document=schema_document,
            )
            started = perf_counter()
            try:
                raw = self._runner.run(
                    argv=argv,
                    stdin=prompt,
                    cwd=cwd,
                    environ=_scrubbed_environment(),
                    timeout_seconds=binding.timeout_seconds,
                    max_output_bytes=binding.max_output_bytes,
                )
            except FileNotFoundError as error:
                raise ModelTransportFailure(
                    "unavailable", "configured subscription CLI is unavailable"
                ) from error
            except subprocess.TimeoutExpired as error:
                raise ModelTransportFailure(
                    "timeout", "subscription CLI exceeded its configured timeout"
                ) from error
            except ModelTransportFailure:
                raise
            except Exception as error:
                raise ModelTransportFailure(
                    "provider_error", "subscription CLI process failed"
                ) from error
            latency_ms = (perf_counter() - started) * 1000

        result = _process_result(raw)
        if result.returncode != 0:
            # Claude prints its session-limit notice on stdout, while Codex often writes
            # login and quota failures on stderr. Classification carries neither stream.
            raise _classified_process_failure(result.stderr + "\n" + result.stdout)
        output = _parse_output(binding.kind, result.stdout)
        errors = sorted(
            self._schema_validator(schema_document).iter_errors(output),
            key=lambda error: list(error.path),
        )
        if errors:
            raise ModelTransportFailure(
                "malformed",
                "subscription CLI response does not match the requested schema",
            )
        return {
            "output": output,
            "metadata": {
                "binding_id": binding.binding_id,
                "transport_kind": binding.kind,
                "executable_version": binding.executable_version,
            },
            "usage": {
                "tokens_in": None,
                "tokens_out": None,
                "cost_usd": None,
                "latency_ms": latency_ms,
                "unknown_reason": (
                    "subscription CLI did not expose attributable token or monetary usage"
                ),
            },
        }


def _binding(value: Mapping[str, object]) -> _Binding:
    if not isinstance(value, Mapping) or set(value) != _ROOT_FIELDS:
        raise ModelPolicyError("runtime binding fields must match CTR-039 exactly")
    if value.get("document_type") != "runtime_binding":
        raise ModelPolicyError("runtime binding document_type is invalid")
    if value.get("schema_version") != "1.0.0":
        raise ModelPolicyError("runtime binding schema_version is unsupported")
    if value.get("fallback_policy") != "forbid":
        raise ModelPolicyError("runtime binding fallback policy must be forbid")
    binding_id = _digest(value.get("binding_id"), "binding_id")
    config_hash = _digest(value.get("config_hash"), "config_hash")
    role = _one_of(
        value.get("role"),
        "role",
        frozenset({"planner", "extractor", "judge", "self_review", "discovery"}),
    )
    provider = _nonblank(value.get("provider"), "provider")
    model = _nonblank(value.get("model"), "model")
    model_version = _nonblank(value.get("model_version"), "model_version")
    raw_transport = value.get("transport")
    if not isinstance(raw_transport, Mapping) or set(raw_transport) != _TRANSPORT_FIELDS:
        raise ModelPolicyError("runtime transport fields must match CTR-039 exactly")
    kind = _one_of(
        raw_transport.get("kind"),
        "transport.kind",
        frozenset({"codex_cli", "claude_cli"}),
    )
    executable = _nonblank(raw_transport.get("executable"), "transport.executable")
    executable_version = _nonblank(
        raw_transport.get("executable_version"), "transport.executable_version"
    )
    expected_mode = "output_schema" if kind == "codex_cli" else "json_schema"
    if raw_transport.get("structured_output_mode") != expected_mode:
        raise ModelPolicyError(
            "runtime transport structured output mode does not match its CLI"
        )
    tool_policy = raw_transport.get("tool_policy")
    # Discovery may use exactly one tool, web search, and only through the Claude CLI, whose
    # --tools list enforces it. It returns links; every page still enters through the Source
    # port. Page fetching and every other tool stay unavailable to every role.
    if tool_policy == "web_search_only":
        if role != "discovery" or kind != "claude_cli":
            raise ModelPolicyError("web search is limited to Claude CLI discovery")
    elif tool_policy != "forbid":
        raise ModelPolicyError("runtime transport tool policy must be forbid")
    elif role == "discovery":
        raise ModelPolicyError("discovery requires the web_search_only tool policy")
    return _Binding(
        binding_id=binding_id,
        config_hash=config_hash,
        role=role,
        provider=provider,
        model=model,
        model_version=model_version,
        kind=kind,
        executable=executable,
        executable_version=executable_version,
        structured_output_mode=expected_mode,
        timeout_seconds=_bounded_integer(
            raw_transport.get("timeout_seconds"), "timeout_seconds", 1, 3600
        ),
        max_output_bytes=_bounded_integer(
            raw_transport.get("max_output_bytes"), "max_output_bytes", 1, 10_485_760
        ),
        request_limit=_bounded_integer(
            raw_transport.get("request_limit"), "request_limit", 1, 100
        ),
        token_limit=_bounded_integer(
            raw_transport.get("token_limit"), "token_limit", 1, 1_000_000
        ),
        tool_policy=str(tool_policy),
    )


def _command(
    binding: _Binding,
    *,
    cwd: Path,
    control: Path,
    schema_document: Mapping[str, object],
) -> tuple[str, ...]:
    if binding.kind == "codex_cli":
        schema_path = control / "response.schema.json"
        schema_path.write_text(
            json.dumps(schema_document, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
            encoding="utf-8",
        )
        return (
            binding.executable,
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--skip-git-repo-check",
            "-C",
            str(cwd),
            "--sandbox",
            "read-only",
            "--json",
            "--model",
            binding.model,
            "--output-schema",
            str(schema_path),
            "-",
        )
    empty_mcp = control / "empty-mcp.json"
    empty_mcp.write_text('{"mcpServers":{}}', encoding="utf-8")
    return (
        binding.executable,
        "-p",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema_document, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
        "--model",
        binding.model,
        "--safe-mode",
        "--restricted",
        "--strict-mcp-config",
        "--mcp-config",
        str(empty_mcp),
        "--disable-slash-commands",
        "--no-chrome",
        "--permission-prompts",
        "none",
        *(
            ("--tools", "WebSearch", "--allowedTools", "WebSearch")
            if binding.tool_policy == "web_search_only"
            else ("--tools", "")
        ),
    )


def _response_schema(
    schema: type[object], *, validator: _ValidatorFactory
) -> Mapping[str, object]:
    factory = getattr(schema, "model_json_schema", None)
    if not callable(factory):
        raise ModelTransportFailure(
            "policy_violation", "response type does not expose a JSON Schema"
        )
    value: object = factory()
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise ModelTransportFailure(
            "policy_violation", "response type returned an invalid JSON Schema"
        )
    document = _strict_response_schema(cast(Mapping[str, object], value))
    try:
        validator.check_schema(document)
    except Exception as error:
        raise ModelTransportFailure(
            "policy_violation", "response type returned an invalid JSON Schema"
        ) from error
    return document


def _strict_response_schema(document: Mapping[str, object]) -> Mapping[str, object]:
    """Close every object in a generated response schema for subscription CLIs.

    Two closures, both required by the strict structured-output mode subscription CLIs use:
    every object forbids properties it did not declare, and every declared property is listed
    in `required` — a field Pydantic left optional (because it has a default) is not omitted
    from the response shape, it is typed to allow `null` and must still be named, or the CLI's
    own schema validator rejects the whole request before any model call happens.
    """

    normalized = {
        key: _strict_schema_value(value) for key, value in document.items()
    }
    if _is_object_schema(normalized):
        additional = normalized.get("additionalProperties")
        if additional is None and "additionalProperties" not in normalized:
            normalized["additionalProperties"] = False
        elif additional is not False:
            raise ModelTransportFailure(
                "policy_violation",
                "subscription CLI response schemas must close every object",
            )
        properties = normalized.get("properties")
        if isinstance(properties, Mapping):
            normalized["required"] = sorted(properties.keys())
    return normalized


def _strict_schema_value(value: object) -> object:
    if isinstance(value, Mapping):
        return _strict_response_schema(value)
    if isinstance(value, list):
        return [_strict_schema_value(item) for item in value]
    return value


def _is_object_schema(document: Mapping[str, object]) -> bool:
    schema_type = document.get("type")
    return (
        schema_type == "object"
        or (
            isinstance(schema_type, list)
            and any(item == "object" for item in schema_type)
        )
        or "properties" in document
    )


def _process_result(value: object) -> CLIProcessResult:
    if not isinstance(value, CLIProcessResult):
        raise ModelTransportFailure(
            "provider_error", "subscription CLI runner returned an invalid result"
        )
    return value


def _parse_output(kind: str, stdout: str) -> Mapping[str, object]:
    try:
        if kind == "codex_cli":
            messages: list[str] = []
            for line in stdout.splitlines():
                if not line.strip():
                    continue
                event: object = json.loads(line)
                if not isinstance(event, Mapping):
                    raise ValueError("event is not an object")
                if _is_tool_event(event):
                    raise ModelTransportFailure(
                        "tool_event", "subscription CLI emitted a forbidden tool event"
                    )
                item = event.get("item")
                if (
                    event.get("type") == "item.completed"
                    and isinstance(item, Mapping)
                    and item.get("type") == "agent_message"
                    and isinstance(item.get("text"), str)
                ):
                    messages.append(cast(str, item["text"]))
            if len(messages) != 1:
                raise ValueError("expected one terminal agent message")
            decoded: object = json.loads(messages[0])
        else:
            envelope: object = json.loads(stdout)
            if not isinstance(envelope, Mapping) or envelope.get("is_error") is not False:
                raise ValueError("Claude result envelope is not successful")
            structured = envelope.get("structured_output")
            if isinstance(structured, Mapping):
                decoded = structured
            else:
                raw_result = envelope.get("result")
                if not isinstance(raw_result, str):
                    raise ValueError("Claude result is missing")
                decoded = json.loads(raw_result)
    except ModelTransportFailure:
        raise
    except (json.JSONDecodeError, TypeError, ValueError) as error:
        raise ModelTransportFailure(
            "malformed", "subscription CLI returned malformed structured output"
        ) from error
    if not isinstance(decoded, Mapping) or not all(isinstance(key, str) for key in decoded):
        raise ModelTransportFailure(
            "malformed", "subscription CLI structured output is not an object"
        )
    return cast(Mapping[str, object], decoded)


def _is_tool_event(value: Mapping[str, object]) -> bool:
    event_type = value.get("type")
    item = value.get("item")
    item_type = item.get("type") if isinstance(item, Mapping) else None
    forbidden = {"command_execution", "file_change", "mcp_tool_call", "tool_use", "web_search"}
    return (
        isinstance(event_type, str)
        and ("tool" in event_type or event_type in forbidden)
    ) or (isinstance(item_type, str) and item_type in forbidden)


# What the CLIs actually print. Codex reports a rejected login as
# "unexpected status 401 Unauthorized: Incorrect API key provided" (2026-09-26).
_AUTH_MARKERS: Final = (
    "authentication",
    "unauthenticated",
    "login",
    "unauthorized",
    "status 401",
    "incorrect api key",
    "invalid api key",
    "invalid x-api-key",
)
_QUOTA_MARKERS: Final = (
    "quota",
    "rate limit",
    "usage limit",
    "session limit",
    "status 429",
    "too many requests",
)


def _classified_process_failure(stderr: str) -> ModelTransportFailure:
    """Classify by known markers only; stderr itself is never carried (it may hold key prefixes)."""
    normalized = stderr.casefold()
    if any(marker in normalized for marker in _AUTH_MARKERS):
        return ModelTransportFailure(
            "unauthenticated", "subscription CLI authentication is unavailable"
        )
    if any(marker in normalized for marker in _QUOTA_MARKERS):
        return ModelTransportFailure(
            "quota", "subscription CLI quota is exhausted"
        )
    return ModelTransportFailure("provider_error", "subscription CLI provider request failed")


def _scrubbed_environment() -> Mapping[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key in _SAFE_ENVIRONMENT_KEYS and isinstance(value, str)
    }


def _digest(value: object, field_name: str) -> str:
    text = _nonblank(value, field_name)
    if len(text) != 64 or any(character not in _SHA256 for character in text):
        raise ModelPolicyError(f"runtime binding {field_name} must be lowercase SHA-256 hex")
    return text


def _nonblank(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ModelPolicyError(f"runtime binding {field_name} must be nonblank")
    return value


def _one_of(value: object, field_name: str, options: frozenset[str]) -> str:
    parsed = _nonblank(value, field_name)
    if parsed not in options:
        raise ModelPolicyError(f"runtime binding {field_name} is unsupported")
    return parsed


def _bounded_integer(
    value: object, field_name: str, minimum: int, maximum: int
) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ModelPolicyError(f"runtime binding {field_name} is outside its bound")
    return value
