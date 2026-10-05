"""Local ingestion processes reuse the canonical signer and independently adjudicating committer."""

from __future__ import annotations

import argparse
import json
import os
import socket
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from nodetrust_orchestration import (
    ArtifactMailbox,
    ArtifactMailboxRoute,
    RunStore,
    atomic_json,
    create_claimset_signer,
    create_claimset_signer_role_step,
    create_claimset_verifier,
    create_committer_role_step,
    create_routed_artifact_mailbox,
)
from nodetrust_orchestration.registry import process_registry_commands
from nodetrust_orchestration.role_steps import _RoleMailbox
from nodetrust_resolution.mentions import link_research_target
from nodetrust_sources.approvals import SourceApprovals, approval_path
from nodetrust_storage import create_committer_database_port

from .knowledge_commands import process_commands, require_control_paths, write_receipt
from .production_ports import (
    _AdjudicatingCommitPort,
    _CommitFunctionsPort,
    _CommitterDatabaseDelegate,
    create_runtime_bound_model_composition,
)


def _check_isolation(profile: Path, role: str) -> None:
    """Refuse unsandboxed startup, including accidental direct CLI invocation."""
    try:
        with socket.create_connection(("127.0.0.1", 8001), timeout=1):
            pass
    except PermissionError:
        pass
    except OSError:
        raise RuntimeError("Network isolation is not enforced") from None
    else:
        raise RuntimeError("Network isolation is not enforced")
    forbidden = profile / ("committer-dsn" if role == "signer" else "signer-private.pem")
    try:
        forbidden.read_bytes()
    except PermissionError:
        return
    raise RuntimeError("Credential isolation is not enforced")


def _research_target_linker(
    functions: _CommitFunctionsPort,
) -> Callable[[str, Mapping[str, object]], Mapping[str, object]]:
    """The analyst's chosen research target, with the names the database records for it."""
    store = RunStore(Path(os.environ.get("NODETRUST_WORKBENCH_ROOT", "artifacts/workbench")))
    names: dict[str, list[str]] = {}

    def link(run_id: str, claim: Mapping[str, object]) -> Mapping[str, object]:
        try:
            target = store.get(run_id).request.target_entity_ref
        except Exception:
            return claim
        if target is None:
            return claim
        key = str(target)
        if key not in names:
            names[key] = functions.entity_names(key)
        return link_research_target(claim, key, names[key])

    return link


def check_model_proxy() -> None:
    """Do not advertise ingestion readiness while the judge's only network route is down."""
    endpoint = "http://127.0.0.1:18089"
    if any(os.environ.get(key) != endpoint for key in ("HTTP_PROXY", "HTTPS_PROXY")):
        raise RuntimeError("Configure the restricted local judge proxy")
    connection = HTTPConnection("127.0.0.1", 18089, timeout=2)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        if response.status != 200 or response.read(3) != b"OK":
            raise RuntimeError("Restricted judge proxy is unavailable")
    finally:
        connection.close()


def record_rejection(profile: Path, config_hash: str, artifact_address: str, code: str) -> None:
    """Durably reject a bad artifact without publishing facts or retrying it forever."""
    digest = artifact_address.removeprefix("sha256:")
    if (
        not artifact_address.startswith("sha256:")
        or len(digest) != 64
        or any(c not in "0123456789abcdef" for c in digest)
    ):
        raise ValueError("Invalid rejected artifact address")
    envelope = profile / "artifacts" / artifact_address / "envelope.json"
    protected = json.loads(envelope.read_text())["protected"]
    # Identifiers only correlate a failure receipt; rejected content is never adjudicated.
    receipt: dict[str, Any] = {
        "run_id": str(UUID(protected["run_id"])),
        "claimset_id": str(UUID(protected["claimset_id"])),
        "ingestion_config_hash": config_hash,
        "status": "failed",
        "failure_stage": "preparation"
        if code == "document-version-conflict"
        else "adjudication"
        if code in {"commit-retries-exhausted", "judge-quota", "judge-unauthenticated"}
        else "verification",
        "rejected_artifact": artifact_address,
        "error_code": code,
        "error": "A source capture conflicts with previously retained metadata. Refresh evidence and prepare a new preview."
        if code == "document-version-conflict"
        else "The judge's subscription session limit is reached. Retry preparation after it resets."
        if code == "judge-quota"
        else "The judge's CLI login was rejected. Log in to Claude again, then retry preparation."
        if code == "judge-unauthenticated"
        else "Preparation failed three times; the reason is in the committer log. Try again from the same evidence to retry."
        if code == "commit-retries-exhausted"
        else "Preparation rejected invalid claim data ("
        + code
        + "). Retry preparation after correcting the producer.",
        "accepted_facts": [],
    }
    rejected = profile / "rejections"
    rejected.mkdir(exist_ok=True)
    atomic_json(rejected / (digest + ".json"), receipt)
    write_receipt(profile / "receipts", receipt)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("signer", "committer"))
    parser.add_argument("--profile", type=Path, required=True)
    args = parser.parse_args()
    profile = args.profile.resolve()
    _check_isolation(profile, args.role)
    config_path = profile / "run-config.json"
    os.environ.setdefault("NODETRUST_SOURCE_APPROVALS", str(profile / "source-approvals.json"))
    config = json.loads(config_path.read_text())
    identifier = config["config_hash"]
    signed = ArtifactMailboxRoute(
        "SignedClaimSetReference", "claimset-signer", "committer", profile / "signed"
    )
    state: dict[str, Any] = {"ready": False, "config_hash": identifier, "role": args.role}
    database = None
    if args.role == "signer":
        if any(
            "DATABASE_URL" in name
            or name in {"PGHOST", "PGPASSWORD", "PGSERVICE", "NODETRUST_WORKBENCH_COMMANDS"}
            for name in os.environ
        ):
            raise SystemExit("Signer refuses database and operator-command capabilities")
        mailbox = create_routed_artifact_mailbox(
            capability="claimset-signer",
            routes=[
                ArtifactMailboxRoute(
                    "ClaimSetPayload", "extractor", "claimset-signer", profile / "unsigned"
                ),
                signed,
            ],
            max_artifact_bytes=16 * 1024 * 1024,
        )
        signer = create_claimset_signer(
            artifact_root=profile / "artifacts",
            key_provider="file",
            key_id=config["orchestration"]["claimset_key_manifest"]["keys"][0]["key_id"],
            private_key_path=profile / "signer-private.pem",
        )
        step = create_claimset_signer_role_step(
            cast(_RoleMailbox, mailbox),
            signer,
            owner_id="workbench-signer",
            recorded_from=lambda: datetime.now(UTC).isoformat(),
        )
        functions = None
    else:
        os.environ["NODETRUST_WORKBENCH_COMMANDS"] = str(profile / "commands")
        os.environ["NODETRUST_WORKBENCH_RECEIPTS"] = str(profile / "receipts")
        database = create_committer_database_port((profile / "committer-dsn").read_text().strip())
        database.probe()
        functions = _CommitFunctionsPort(cast(_CommitterDatabaseDelegate, database))

        def judge_factory() -> Any:
            return create_runtime_bound_model_composition(
                run_config_path=config_path,
                expected_config_hash=identifier,
                runtime_binding_path=profile / "judge-binding.json",
                assignment_role="judge",
                endpoint_allowlist=("https://api.anthropic.com",),
                credential="",
            )

        judge = judge_factory()
        judge.probe()
        verifier = create_claimset_verifier(
            artifact_root=profile / "artifacts",
            run_config_path=config_path,
            expected_config_hash=identifier,
        )
        mailbox = create_routed_artifact_mailbox(
            capability="committer", routes=[signed], max_artifact_bytes=16 * 1024 * 1024
        )
        step = create_committer_role_step(
            cast(_RoleMailbox, mailbox),
            verifier,
            _AdjudicatingCommitPort(
                judge=judge,
                commit_port=functions,
                judge_factory=judge_factory,
                link_target=_research_target_linker(functions),
                fact_state=functions.fact_state,
            ),
            owner_id="workbench-committer",
            on_rejection=lambda address, code: record_rejection(profile, identifier, address, code),
        )
    # A previous run of this single-instance role may have stopped mid-artifact; its leases
    # would otherwise stay leased forever and the analyst's preparation would never finish.
    inbox, actor = (profile / "unsigned", "claimset-signer") if args.role == "signer" else (
        profile / "signed",
        "committer",
    )
    recovered = ArtifactMailbox(inbox, max_artifact_bytes=16 * 1024 * 1024).recover_owned_leases(
        target_actor=actor, owner_id=f"workbench-{args.role}"
    )
    if recovered:
        print(json.dumps({"role": args.role, "recovered_leases": recovered}), flush=True)
    state["ready"] = True

    def heartbeat() -> None:
        while True:
            atomic_json(
                profile / "health" / (args.role + ".json"),
                {**state, "updated_at": datetime.now(UTC).isoformat()},
            )
            time.sleep(5)

    (profile / "health").mkdir(exist_ok=True)
    threading.Thread(target=heartbeat, daemon=True).start()
    next_probe = 0.0
    while True:
        try:
            if database is not None and time.monotonic() >= next_probe:
                check_model_proxy()
                database.probe()
                next_probe = time.monotonic() + 15
            if functions is not None:
                process_commands(functions)
                commands_root, receipts_root = require_control_paths()
                process_registry_commands(
                    commands_root,
                    receipts_root,
                    RunStore(Path(os.environ.get("NODETRUST_WORKBENCH_ROOT", "artifacts/workbench"))),
                    functions,
                    SourceApprovals(approval_path()).require_current,
                )
            result = step.run_once()
            if result.failure_codes:
                state.update(ready=False, error=", ".join(result.failure_codes))
                print(json.dumps({"role": args.role, "errors": result.failure_codes}), flush=True)
                time.sleep(10)
            else:
                state.update(ready=True, error=None)
        except Exception as error:
            state.update(ready=False, error=type(error).__name__)
            print(json.dumps({"role": args.role, "error": type(error).__name__}), flush=True)
            time.sleep(5)
        time.sleep(1)


if __name__ == "__main__":
    main()
