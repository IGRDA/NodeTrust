"""Integration contract for the canonical generated-artifact verifier."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
VERIFY_GENERATED = REPOSITORY_ROOT / "scripts" / "verify-generated.sh"
GENERATED_ARTIFACTS = (
    REPOSITORY_ROOT
    / "packages"
    / "contracts-codegen"
    / "generated"
    / "python"
    / "nodetrust_contracts"
    / "__init__.py",
    REPOSITORY_ROOT / "packages" / "contracts-codegen" / "generated" / "typescript" / "index.ts",
)


def test_generated_verifier_runs_from_an_arbitrary_cwd_without_mutation(
    tmp_path: Path,
) -> None:
    before = {artifact: artifact.read_bytes() for artifact in GENERATED_ARTIFACTS}
    caller_cwd = tmp_path / "arbitrary caller cwd"
    caller_cwd.mkdir()

    completed = subprocess.run(
        [str(VERIFY_GENERATED), str(REPOSITORY_ROOT)],
        cwd=caller_cwd,
        check=False,
        capture_output=True,
        text=True,
    )

    after = {artifact: artifact.read_bytes() for artifact in GENERATED_ARTIFACTS}
    assert after == before, "generated verification must not change either committed artifact"
    diagnostic = f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    assert completed.returncode == 0, diagnostic
    assert "generated_drift passed" in completed.stdout.splitlines(), diagnostic


def test_generated_verifier_still_catches_real_drift(tmp_path: Path) -> None:
    """The verifier must fail closed on real drift regardless of unrelated worktree state.

    This branch's own generated directory already carries unrelated uncommitted edits at
    the time this test runs — proving the positive case above (`generated_drift passed`
    on an already-dirty tree) already exercises that state. This test proves the other
    half: corrupting one generated artifact is still caught as real drift, not masked by
    removing the old blanket `git status` gate.
    """

    corrupted_artifact = GENERATED_ARTIFACTS[0]
    original = corrupted_artifact.read_bytes()
    try:
        corrupted_artifact.write_bytes(original + b"\n# deliberately corrupted for this test\n")

        completed = subprocess.run(
            [str(VERIFY_GENERATED), str(REPOSITORY_ROOT)],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
        )
    finally:
        corrupted_artifact.write_bytes(original)

    diagnostic = f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    assert completed.returncode != 0, diagnostic
    assert "drift" in (completed.stdout + completed.stderr).lower(), diagnostic
