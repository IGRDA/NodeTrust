"""`eval ingestion`/`eval canary` command grammar, and `eval_support`'s Langfuse-only recording.

Neither `eval canary` nor `eval ingestion` had any grammar coverage before this: both dispatch
straight to a live, bounded evaluation function with no `services` injection seam, so the only
thing cheaply, hermetically testable at the CLI boundary is that malformed grammar is rejected
*before* that live function is ever called. The live functions themselves were proved end to end
against the real local Postgres, cached corpus and (for `eval canary`) real subscription-CLI
judges in this same session — see `experiments/results/006-evaluation-observability.md`.

`eval_support` used to also write every span to a local Postgres experiment registry, read back
by a now-removed `/evals` web page. That was a redundant duplicate of what Langfuse already does
(see `eval_support`'s module docstring) and is gone; Langfuse is now the sole recorder, so a
missing credential must fail the command closed rather than silently record nothing.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from typing import Protocol, cast

import nodetrust_cli.main as main_module
import pytest

# `nodetrust_cli/__init__.py` re-exports `main` as a thin wrapper around this same submodule's
# own `main` function; called directly here so patching `main_module.run_eval_ingestion`/
# `run_eval_canary` below (attributes of this exact module object) is guaranteed to affect the
# call — going through the package-level wrapper would still work, but importing both the
# submodule and the package's re-exported name in one file is a real footgun: the submodule
# import rebinds the package's `main` attribute to itself, and import order then silently
# decides which one `from nodetrust_cli import main` would have captured.
public_main = main_module.main


class _Main(Protocol):
    def __call__(
        self, argv: Sequence[str], *, stdout: io.StringIO, stderr: io.StringIO
    ) -> int: ...


main = cast(_Main, public_main)


def _invoke(argv: Sequence[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    exit_code = main(argv, stdout=stdout, stderr=stderr)
    return exit_code, stdout.getvalue(), stderr.getvalue()


@pytest.mark.parametrize(
    "argv",
    [["eval", "canary", "unexpected"], ["eval", "canary", "--flag"]],
)
def test_invalid_eval_canary_grammar_fails_before_the_live_function_runs(
    monkeypatch: pytest.MonkeyPatch, argv: list[str],
) -> None:
    calls: list[object] = []

    def _fake() -> dict[str, object]:
        calls.append(1)
        return {}

    monkeypatch.setattr(main_module, "run_eval_canary", _fake)

    exit_code, stdout, stderr = _invoke(argv)

    assert exit_code == 2
    assert stdout == ""
    assert stderr.strip()
    assert calls == []


@pytest.mark.parametrize(
    "argv",
    [["eval", "ingestion", "unexpected"], ["eval", "ingestion", "--flag"]],
)
def test_invalid_eval_ingestion_grammar_fails_before_the_live_function_runs(
    monkeypatch: pytest.MonkeyPatch, argv: list[str],
) -> None:
    calls: list[object] = []

    def _fake() -> dict[str, object]:
        calls.append(1)
        return {}

    monkeypatch.setattr(main_module, "run_eval_ingestion", _fake)

    exit_code, stdout, stderr = _invoke(argv)

    assert exit_code == 2
    assert stdout == ""
    assert stderr.strip()
    assert calls == []


def test_eval_ingestion_dispatches_to_the_live_function_and_renders_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main_module, "run_eval_ingestion", lambda: {"run_id": "abc"})

    exit_code, stdout, stderr = _invoke(["eval", "ingestion"])

    assert exit_code == 0
    assert stderr == ""
    assert '"run_id":"abc"' in stdout


def test_eval_canary_dispatches_to_the_live_function_and_renders_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main_module, "run_eval_canary", lambda: {"run_id": "xyz"})

    exit_code, stdout, stderr = _invoke(["eval", "canary"])

    assert exit_code == 0
    assert stderr == ""
    assert '"run_id":"xyz"' in stdout


def test_eval_canary_fails_closed_without_langfuse_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Langfuse is the sole recorder now: running without it must be a loud, actionable error,
    not a silent no-op (the old Postgres registry fallback is gone).
    """

    from nodetrust_cli.eval_canary import run_eval_canary
    from nodetrust_cli.eval_support import LangfuseNotConfiguredError

    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    with pytest.raises(LangfuseNotConfiguredError, match="LANGFUSE_PUBLIC_KEY"):
        run_eval_canary()


def test_eval_ingestion_fails_closed_without_langfuse_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nodetrust_cli.eval_ingestion import run_eval_ingestion
    from nodetrust_cli.eval_support import LangfuseNotConfiguredError

    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    with pytest.raises(LangfuseNotConfiguredError, match="LANGFUSE_PUBLIC_KEY"):
        run_eval_ingestion()


def test_build_recorder_names_and_tags_its_trace_so_runs_are_told_apart_in_langfuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other half of "ordered and separated in Langfuse": every recorder built here must
    carry a distinct, human-readable trace name and tag set, not just a shared trace_id.
    """

    from nodetrust_cli import eval_support

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")

    captured: dict[str, object] = {}

    class _FakeClient:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

        def create_event(self, **fields: object) -> object:
            return None

    monkeypatch.setattr(
        "nodetrust_observability.langfuse.HttpLangfuseIngestionClient", _FakeClient,
    )

    eval_support.build_recorder(trace_name="daily-ingestion-refresh", tags=["daily-ingestion"])

    assert captured["trace_name"] == "daily-ingestion-refresh"
    assert captured["tags"] == ["daily-ingestion"]
