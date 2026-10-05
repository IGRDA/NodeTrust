"""ARC-008 contract for shipping the generated Python boundary as a package.

Primary-Spec: ARC-008

The generated source tree is not an import mechanism. This test builds the real
contracts-codegen distribution offline, installs only that wheel into an isolated target,
and imports ``nodetrust_contracts`` from the installed target.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
GENERATOR_PATH = PACKAGE_ROOT / "src" / "nodetrust_contracts_codegen" / "generate.py"
PYTHON_ARTIFACT = PACKAGE_ROOT / "generated" / "python" / "nodetrust_contracts" / "__init__.py"
TYPESCRIPT_ARTIFACT = PACKAGE_ROOT / "generated" / "typescript" / "index.ts"
GENERATED_PACKAGE_MEMBER = "nodetrust_contracts/__init__.py"
SOURCE_DATE_EPOCH = "315532800"


def _offline_environment(*, hash_seed: str) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.update(
        {
            "NO_COLOR": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_INDEX": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": hash_seed,
            "SOURCE_DATE_EPOCH": SOURCE_DATE_EPOCH,
            "UV_FROZEN": "1",
            "UV_NO_PROGRESS": "1",
            "UV_OFFLINE": "1",
            "UV_PYTHON_DOWNLOADS": "never",
        }
    )
    return environment


def _run(
    command: Sequence[str],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout: int = 60,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        cwd=cwd,
        env=dict(environment),
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _assert_succeeded(
    result: subprocess.CompletedProcess[str],
    operation: str,
) -> None:
    assert result.returncode == 0, (
        f"{operation} failed with exit {result.returncode}. The packaging proof is "
        "offline, so this is not an invitation to contact an index.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _uv_executable() -> str:
    executable = shutil.which("uv")
    assert executable is not None, "the frozen workspace harness must provide uv"
    return executable


def _copy_package_source(destination: Path) -> Path:
    shutil.copytree(
        PACKAGE_ROOT,
        destination,
        ignore=shutil.ignore_patterns(
            "*.egg-info",
            "__pycache__",
            ".mypy_cache",
            ".pytest_cache",
            ".ruff_cache",
            "build",
        ),
    )
    return destination


def _build_wheel(
    source_directory: Path,
    output_directory: Path,
    *,
    hash_seed: str,
) -> Path:
    output_directory.mkdir(parents=True)
    result = _run(
        (
            _uv_executable(),
            "build",
            "--offline",
            "--no-index",
            "--no-python-downloads",
            "--no-progress",
            "--color",
            "never",
            "--no-build-isolation",
            "--no-build-logs",
            "--no-create-gitignore",
            "--wheel",
            "--python",
            sys.executable,
            "--out-dir",
            str(output_directory),
            str(source_directory),
        ),
        cwd=source_directory,
        environment=_offline_environment(hash_seed=hash_seed),
        timeout=120,
    )
    _assert_succeeded(result, "offline wheel build")
    wheels = tuple(sorted(output_directory.glob("*.whl")))
    assert len(wheels) == 1, f"contracts-codegen must build exactly one wheel, found {wheels!r}"
    return wheels[0]


def _wheel_members(wheel: Path) -> tuple[str, ...]:
    with zipfile.ZipFile(wheel) as archive:
        return tuple(sorted(archive.namelist()))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _expected_public_roots() -> tuple[str, ...]:
    names: list[str] = []
    for path in sorted(SCHEMA_ROOT.glob("*.schema.json")):
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict), f"{path.name} must contain a JSON object"
        title = cast(dict[object, object], parsed).get("title")
        assert isinstance(title, str) and title, (
            f"{path.name} must name its generated root contract"
        )
        names.append(title)
    assert names, "ARC-008 requires at least one generated root contract"
    assert len(names) == len(set(names)), "schema titles must be unique public names"
    return tuple(sorted(names))


def _install_wheel(wheel: Path, target: Path) -> None:
    target.mkdir(parents=True)
    result = _run(
        (
            _uv_executable(),
            "pip",
            "install",
            "--offline",
            "--no-index",
            "--no-deps",
            "--no-progress",
            "--color",
            "never",
            "--python",
            sys.executable,
            "--target",
            str(target),
            str(wheel),
        ),
        cwd=target,
        environment=_offline_environment(hash_seed="0"),
    )
    _assert_succeeded(result, "offline wheel installation")


def _probe_installed_package(
    target: Path,
    expected_names: tuple[str, ...],
) -> dict[str, object]:
    probe = """
import importlib
import json
import pathlib
import sys

target = pathlib.Path(sys.argv[1]).resolve()
expected = tuple(json.loads(sys.argv[2]))
sys.path.insert(0, str(target))
module = importlib.import_module("nodetrust_contracts")
origin = pathlib.Path(module.__file__).resolve()
try:
    origin.relative_to(target)
except ValueError as error:
    raise AssertionError(f"import escaped installed target: {origin}") from error
public = getattr(module, "__all__", None)
if not isinstance(public, tuple) or not all(isinstance(name, str) for name in public):
    raise AssertionError("nodetrust_contracts.__all__ must be a tuple of public names")
missing_attributes = [name for name in expected if not hasattr(module, name)]
print(json.dumps({
    "module_file": str(origin),
    "public": list(public),
    "missing_attributes": missing_attributes,
}, sort_keys=True))
"""
    result = _run(
        (
            sys.executable,
            "-I",
            "-c",
            probe,
            str(target),
            json.dumps(expected_names, separators=(",", ":")),
        ),
        cwd=target,
        environment=_offline_environment(hash_seed="0"),
    )
    _assert_succeeded(result, "isolated installed-package import")
    parsed: object = json.loads(result.stdout)
    assert isinstance(parsed, dict), "import probe must return one JSON object"
    return cast(dict[str, object], parsed)


def test_generated_contract_source_is_drift_clean_without_network() -> None:
    result = _run(
        (
            sys.executable,
            str(GENERATOR_PATH),
            "--schema-dir",
            str(SCHEMA_ROOT),
            "--python-out",
            str(PYTHON_ARTIFACT),
            "--typescript-out",
            str(TYPESCRIPT_ARTIFACT),
            "--check",
        ),
        cwd=REPOSITORY_ROOT,
        environment=_offline_environment(hash_seed="0"),
    )
    _assert_succeeded(result, "non-mutating generated-contract drift check")
    assert "EvidenceSpanProposal" in _expected_public_roots()


def test_built_distribution_installs_and_imports_every_generated_root(
    tmp_path: Path,
) -> None:
    first_source = _copy_package_source(tmp_path / "source-one")
    second_source = _copy_package_source(tmp_path / "source-two")
    first_wheel = _build_wheel(
        first_source,
        tmp_path / "build-one",
        hash_seed="1",
    )
    second_wheel = _build_wheel(
        second_source,
        tmp_path / "build-two",
        hash_seed="8675309",
    )

    first_members = _wheel_members(first_wheel)
    second_members = _wheel_members(second_wheel)
    assert GENERATED_PACKAGE_MEMBER in first_members, (
        "nodetrust-contracts-codegen built successfully but omitted "
        f"{GENERATED_PACKAGE_MEMBER}; generated/python is source material, not an "
        "import path"
    )
    assert GENERATED_PACKAGE_MEMBER in second_members
    assert first_members == second_members
    assert _sha256(first_wheel) == _sha256(second_wheel), (
        "fixed SOURCE_DATE_EPOCH and schema inputs must produce byte-identical wheels"
    )
    assert not any("generated/python" in member for member in first_members), (
        "the wheel must install nodetrust_contracts at its canonical package path"
    )

    install_target = tmp_path / "installed"
    _install_wheel(first_wheel, install_target)
    expected_names = _expected_public_roots()
    result = _probe_installed_package(install_target, expected_names)

    module_file = result.get("module_file")
    public = result.get("public")
    missing_attributes = result.get("missing_attributes")
    assert isinstance(module_file, str)
    assert Path(module_file).is_relative_to(install_target.resolve())
    assert public == list(expected_names)
    assert missing_attributes == []
    assert "EvidenceSpanProposal" in expected_names
