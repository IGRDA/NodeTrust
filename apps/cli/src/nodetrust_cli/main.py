"""Framework-neutral command grammar for the NodeTrust operator surface."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Protocol, TextIO, cast

from .audit import export_audit
from .compose import compose_preflight
from .corpus import seed_corpus
from .corpus_delta import delta_corpus, refresh_corpus
from .corpus_verify import verify_corpus
from .dev import DevCommandError, dev_down, dev_migrate, dev_up
from .eval import score_artifact
from .eval_canary import run_eval_canary
from .eval_ingestion import run_eval_ingestion
from .facts import explain_fact
from .graph import rebuild_graph
from .recovery import (
    RecoveryUsageError,
    execute_recovery,
    parse_recovery_command,
    recovery_operational_payload,
    recovery_success_payload,
    recovery_usage_payload,
)
from .research import research
from .run import replay_scenario, run_status, start_run
from .runs import run_telemetry
from .runtime import (
    RuntimeCommandError,
    RuntimeScorer,
    RuntimeServices,
    create_recovery_runtime,
    load_config,
)
from .seed import seed_gleif


class _UsageError(ValueError):
    """A rejected command that has not invoked any capability."""


def _nonblank(value: str, *, label: str) -> str:
    if not value.strip():
        raise _UsageError(f"{label} must not be blank")
    return value


def _exact_options(
    tokens: Sequence[str],
    *,
    required: tuple[str, ...],
    optional: tuple[str, ...] = (),
) -> dict[str, str]:
    if len(tokens) % 2:
        raise _UsageError("each option requires exactly one value")
    values: dict[str, str] = {}
    allowed = {*required, *optional}
    for index in range(0, len(tokens), 2):
        option = tokens[index]
        if option not in allowed:
            raise _UsageError(f"unknown option {option!r}")
        if option in values:
            raise _UsageError(f"option {option} may be supplied only once")
        values[option] = _nonblank(tokens[index + 1], label=option)
    missing = tuple(option for option in required if option not in values)
    if missing:
        raise _UsageError("missing required option " + ", ".join(missing))
    return values


class _RuntimeOperations(Protocol):
    def migrate_database(self) -> Mapping[str, object]: ...

    def verify_mcp_roster(self) -> Mapping[str, object]: ...


class _DataReportOperations(Protocol):
    def data_report(self, *, snapshot_id: str, config_hash: str) -> Mapping[str, object]: ...


class _BrainCycleOperations(Protocol):
    def brain_cycle(self, *, max_runs_per_cycle: int) -> Mapping[str, object]: ...


def _one_argument(tokens: Sequence[str], *, usage: str) -> str:
    if len(tokens) != 1:
        raise _UsageError(f"usage: {usage}")
    return _nonblank(tokens[0], label=usage)


def _dispatch(
    argv: Sequence[str],
    *,
    services: object,
    scorer: object,
) -> Mapping[str, object]:
    if not argv:
        raise _UsageError("a command is required")

    if argv[0] == "run" and len(argv) >= 2 and argv[1] == "status":
        run_id = _one_argument(argv[2:], usage="run status <run-id>")
        return run_status(services, run_id=run_id)

    if argv[0] == "run":
        options = _exact_options(argv[1:], required=("--entity", "--as-of"))
        try:
            date.fromisoformat(options["--as-of"])
        except ValueError as error:
            raise _UsageError("--as-of must be an ISO calendar date") from error
        return start_run(
            services,
            entity_id=options["--entity"],
            as_of=options["--as-of"],
        )

    if argv[0] == "replay":
        options = _exact_options(
            argv[1:],
            required=("--scenario", "--days"),
            optional=("--config",),
        )
        try:
            days = int(options["--days"])
        except ValueError as error:
            raise _UsageError("--days must be a positive integer") from error
        if days <= 0:
            raise _UsageError("--days must be a positive integer")
        config_path = options.get("--config")
        return replay_scenario(
            services,
            scenario_id=options["--scenario"],
            days=days,
            config=(load_config(config_path) if config_path is not None else None),
            config_path=config_path,
        )

    if tuple(argv) == ("db", "migrate"):
        if "NODETRUST_DATABASE_URL" not in os.environ and (
            Path.cwd() / ".dev-secrets" / "env"
        ).is_file():
            return dev_migrate()
        return cast(_RuntimeOperations, services).migrate_database()

    if tuple(argv) == ("dev", "up"):
        return dev_up()

    if tuple(argv) == ("dev", "down"):
        return dev_down()

    if tuple(argv[:2]) == ("seed", "corpus"):
        tokens = tuple(argv[2:])
        from_cache = "--from-cache" in tokens
        if tuple(token for token in tokens if token != "--from-cache"):
            raise _UsageError("usage: seed corpus [--from-cache]")
        return seed_corpus(from_cache=from_cache)

    if tuple(argv[:2]) == ("runs", "telemetry"):
        if len(argv) != 2:
            raise _UsageError("usage: runs telemetry")
        return run_telemetry()

    if tuple(argv[:2]) == ("eval", "canary"):
        if len(argv) != 2:
            raise _UsageError("usage: eval canary")
        return dict(run_eval_canary())

    if tuple(argv[:2]) == ("eval", "ingestion"):
        if len(argv) != 2:
            raise _UsageError("usage: eval ingestion")
        return dict(run_eval_ingestion())

    if tuple(argv[:1]) == ("research",):
        names = [name for name in argv[1:] if not name.startswith("--")]
        if not names:
            raise _UsageError("usage: research <company name> [<company name> ...]")
        return research(names)

    if tuple(argv[:2]) == ("corpus", "verify"):
        if len(argv) != 2:
            raise _UsageError("usage: corpus verify")
        return verify_corpus()

    if tuple(argv[:2]) == ("corpus", "refresh"):
        tokens = tuple(argv[2:])
        observe_only = "--no-retain" in tokens
        if tuple(token for token in tokens if token != "--no-retain"):
            raise _UsageError("usage: corpus refresh [--no-retain]")
        # Refresh never writes a fact. `--no-retain` additionally suppresses retaining the new
        # document versions, for an operator who only wants to look.
        return refresh_corpus(commit=not observe_only)

    if tuple(argv[:2]) == ("corpus", "delta"):
        tokens = tuple(argv[2:])
        dry_run = "--dry-run" in tokens
        options = _exact_options(
            tuple(token for token in tokens if token != "--dry-run"), required=("--since",)
        )
        return delta_corpus(since=options["--since"], commit=not dry_run)

    if tuple(argv[:2]) == ("data", "report"):
        options = _exact_options(argv[2:], required=("--snapshot-id", "--config-hash"))
        snapshot_id = options["--snapshot-id"]
        if len(snapshot_id) != 64 or any(character not in "0123456789abcdef" for character in snapshot_id):
            raise _UsageError("--snapshot-id must be lowercase SHA-256 hex")
        config_hash = options["--config-hash"]
        if len(config_hash) != 64 or any(character not in "0123456789abcdef" for character in config_hash):
            raise _UsageError("--config-hash must be lowercase SHA-256 hex")
        return cast(_DataReportOperations, services).data_report(
            snapshot_id=snapshot_id, config_hash=config_hash
        )

    if tuple(argv[:2]) == ("brain", "cycle"):
        options = _exact_options(argv[2:], required=("--max-runs",))
        raw_max_runs = options["--max-runs"]
        if not raw_max_runs.isdigit() or int(raw_max_runs) < 1:
            raise _UsageError("--max-runs must be a positive integer")
        return cast(_BrainCycleOperations, services).brain_cycle(
            max_runs_per_cycle=int(raw_max_runs)
        )

    if tuple(argv[:2]) == ("seed", "gleif"):
        tokens = tuple(argv[2:])
        from_cache = "--from-cache" in tokens
        options = _exact_options(
            tuple(token for token in tokens if token != "--from-cache"), required=("--leis",)
        )
        return seed_gleif(leis_path=options["--leis"], from_cache=from_cache)

    if tuple(argv) == ("mcp", "verify"):
        return cast(_RuntimeOperations, services).verify_mcp_roster()

    if tuple(argv[:2]) == ("facts", "explain"):
        fact_id = _one_argument(argv[2:], usage="facts explain <fact-id>")
        return explain_fact(services, fact_id=fact_id)

    if tuple(argv[:2]) == ("audit", "export"):
        options = _exact_options(
            argv[2:],
            required=("--citation-chain-id", "--format", "--output"),
        )
        return export_audit(
            services,
            citation_chain_id=options["--citation-chain-id"],
            output_format=options["--format"],
            output_path=options["--output"],
        )

    if tuple(argv[:2]) == ("graph", "rebuild"):
        if len(argv) != 2:
            raise _UsageError("usage: graph rebuild")
        return rebuild_graph(services)

    if tuple(argv[:2]) == ("eval", "score"):
        run_artifact = _one_argument(argv[2:], usage="eval score <run-artifact>")
        return score_artifact(scorer, run_artifact=run_artifact)

    if tuple(argv[:2]) == ("eval", "assemble"):
        if len(argv) != 4:
            raise _UsageError("usage: eval assemble <run-id> <output-path>")
        run_id = _nonblank(argv[2], label="eval assemble <run-id>")
        output_path = _nonblank(argv[3], label="eval assemble <output-path>")
        return cast(RuntimeServices, services).assemble_evaluation_artifact(
            run_id=run_id,
            output_path=output_path,
        )

    raise _UsageError("unknown command; use run, replay, db, mcp, facts, audit, graph, or eval")


def main(
    argv: Sequence[str] | None = None,
    *,
    services: object | None = None,
    scorer: object | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Parse one bounded command, invoke one capability, and render JSON."""

    arguments = tuple(sys.argv[1:] if argv is None else argv)
    output = sys.stdout if stdout is None else stdout
    errors = sys.stderr if stderr is None else stderr
    if arguments[:1] == ("recovery",):
        return _run_recovery(arguments[1:], stdout=output, stderr=errors)
    if arguments[:1] == ("compose",):
        return _run_compose(arguments[1:], stdout=output)

    selected_services = RuntimeServices() if services is None else services
    selected_scorer = RuntimeScorer() if scorer is None else scorer

    try:
        result = _dispatch(
            arguments,
            services=selected_services,
            scorer=selected_scorer,
        )
    except _UsageError as error:
        errors.write(f"{error}\n")
        return 2
    except (DevCommandError, RuntimeCommandError, ValueError) as error:
        errors.write(f"{error}\n")
        return 1
    except Exception as error:
        errors.write(f"operation failed ({type(error).__name__})\n")
        return 1

    json.dump(result, output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    output.write("\n")
    return 0


def _run_recovery(
    arguments: Sequence[str],
    *,
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    try:
        command = parse_recovery_command(arguments)
    except RecoveryUsageError as error:
        _write_json(recovery_usage_payload(error.operation), stderr)
        return 2

    try:
        runtime = create_recovery_runtime(
            operation=command.operation,
            environment=os.environ,
        )
        result = execute_recovery(command, runtime)
    except Exception as error:
        _write_json(recovery_operational_payload(command.operation, error), stderr)
        return 1

    _write_json(recovery_success_payload(command.operation, result), stdout)
    return 0


def _run_compose(arguments: Sequence[str], *, stdout: TextIO) -> int:
    """Run the local preflight before any runtime capability is constructed."""

    status, payload = compose_preflight(tuple(arguments), environment=os.environ)
    _write_json(payload, stdout)
    return status


def _write_json(payload: Mapping[str, object], stream: TextIO) -> None:
    json.dump(payload, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    stream.write("\n")
