"""Research-run submission and status routes."""

from typing import Protocol
from uuid import UUID

from fastapi import FastAPI, status
from nodetrust_contracts import M1ArtifactAssemblyBundle, QueryProfile, RunEnvelope


class RunPorts(Protocol):
    """Start and inspect asynchronous research runs."""

    def start_run(self, request: QueryProfile) -> RunEnvelope: ...

    def get_run(self, run_id: UUID) -> RunEnvelope: ...

    def get_m1_artifact_assembly_bundle(self, run_id: UUID) -> M1ArtifactAssemblyBundle: ...


def register_run_routes(app: FastAPI, ports: RunPorts) -> None:
    """Bind asynchronous run operations to HTTP."""
    @app.post(
        "/runs",
        response_model=RunEnvelope,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def start_run(request: QueryProfile) -> RunEnvelope:
        return ports.start_run(request)

    @app.get("/runs/{run_id}", response_model=RunEnvelope)
    def get_run(run_id: UUID) -> RunEnvelope:
        return ports.get_run(run_id)

    @app.get(
        "/runs/{run_id}/evaluation-artifact-input",
        response_model=M1ArtifactAssemblyBundle,
    )
    def get_m1_artifact_assembly_bundle(run_id: UUID) -> M1ArtifactAssemblyBundle:
        """Return one closed, completed scorer-input snapshot."""

        return ports.get_m1_artifact_assembly_bundle(run_id)
