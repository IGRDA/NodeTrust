from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest
import rfc8785

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SCENARIO_ID = "86000000-0000-4000-8000-000000000001"
CORPUS_NAME = f"{SCENARIO_ID}.timeline.json"
FIRST_DATE = date(2026, 7, 1)
DAY_COUNT = 7
MAX_FILE_BYTES = 65_536
MAX_RECORDINGS = 32

type _JsonValue = None | bool | int | float | str | list[_JsonValue] | dict[str, _JsonValue]


def _canonical_bytes(value: object) -> bytes:
    return rfc8785.dumps(cast(_JsonValue, value))


def _identity(value: object) -> str:
    return f"sha256:{sha256(_canonical_bytes(value)).hexdigest()}"


def _write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )


@dataclass(frozen=True, slots=True)
class _TimelineFiles:
    config_path: Path
    corpus_root: Path
    recordings_root: Path
    checkpoints_root: Path
    descriptor_path: Path
    descriptor: dict[str, object]


def _timeline_files(tmp_path: Path) -> _TimelineFiles:
    selected_config: dict[str, object] = {
        "schema_version": "1.0.0",
        "world_clock": {"mode": "synthetic", "seed": 65_537},
    }
    config_hash = sha256(_canonical_bytes(selected_config)).hexdigest()
    retained_config = {**selected_config, "config_hash": config_hash}
    dates = tuple(FIRST_DATE + timedelta(days=offset) for offset in range(DAY_COUNT))
    days: list[dict[str, object]] = []
    daily_inputs: list[dict[str, object]] = []
    for offset, simulated_date in enumerate(dates):
        run_input: dict[str, object] = {
            "config": deepcopy(selected_config),
            "config_hash": f"sha256:{config_hash}",
            "typed_input": {
                "scenario_id": SCENARIO_ID,
                "simulated_date": simulated_date.isoformat(),
            },
            "requests": [{"request_id": "source.fetch"}],
        }
        daily_inputs.append(run_input)
        days.append(
            {
                "simulated_date": simulated_date.isoformat(),
                "capture_run_id": str(
                    UUID(f"86000000-0000-4000-8000-{offset + 2:012d}")
                ),
                "run_input": run_input,
            }
        )

    descriptor: dict[str, object] = {
        "schema_version": "1.0.0",
        "corpus_id": "86000000-0000-4000-8000-000000000100",
        "captured_at": "2026-07-08T00:00:00Z",
        "corpus_digest": _identity(daily_inputs),
        "recording_manifest_sha256": f"sha256:{'a' * 64}",
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "day_count": DAY_COUNT,
        "days": days,
    }
    config_path = tmp_path / "selected-config.json"
    corpus_root = tmp_path / "corpus"
    recordings_root = tmp_path / "recordings"
    checkpoints_root = tmp_path / "checkpoints"
    corpus_root.mkdir()
    recordings_root.mkdir()
    checkpoints_root.mkdir()
    descriptor_path = corpus_root / CORPUS_NAME
    _write_json(config_path, retained_config)
    _write_json(descriptor_path, descriptor)
    return _TimelineFiles(
        config_path=config_path,
        corpus_root=corpus_root,
        recordings_root=recordings_root,
        checkpoints_root=checkpoints_root,
        descriptor_path=descriptor_path,
        descriptor=descriptor,
    )


def _install_adversarial_timeline(
    tmp_path: Path,
) -> tuple[Path, Path, Mapping[str, str]]:
    site_directory = tmp_path / "site"
    site_directory.mkdir()
    invocation_path = tmp_path / "timeline-invoked.json"
    forbidden_path = tmp_path / "forbidden-live-capability.txt"
    (site_directory / "sitecustomize.py").write_text(
        "from __future__ import annotations\n"
        "import builtins\n"
        "import hashlib\n"
        "import json\n"
        "import os\n"
        "import socket\n"
        "from pathlib import Path\n"
        "from uuid import UUID\n"
        "import rfc8785\n"
        "import nodetrust_simulation\n"
        "_real_import = builtins.__import__\n"
        "_forbidden = Path(os.environ['NODETRUST_TEST_FORBIDDEN_CAPABILITY'])\n"
        "def _deny(kind):\n"
        "    _forbidden.write_text(kind, encoding='utf-8')\n"
        "    raise RuntimeError('live capability forbidden during replay')\n"
        "def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):\n"
        "    forbidden = ('nodetrust_sources', 'nodetrust_models', "
        "'nodetrust_simulation.capture')\n"
        "    if name.startswith(forbidden):\n"
        "        _deny('import:' + name)\n"
        "    return _real_import(name, globals, locals, fromlist, level)\n"
        "builtins.__import__ = _guarded_import\n"
        "socket.create_connection = lambda *args, **kwargs: _deny('network')\n"
        "socket.getaddrinfo = lambda *args, **kwargs: _deny('dns')\n"
        "try:\n"
        "    import psycopg\n"
        "except ImportError:\n"
        "    pass\n"
        "else:\n"
        "    psycopg.connect = lambda *args, **kwargs: _deny('database')\n"
        "def _invoke(*, corpus_root, corpus_path, recordings_root, checkpoints_root, "
        "run_ids, execution_orders, max_days, max_recordings, max_file_bytes):\n"
        "    del recordings_root, checkpoints_root, execution_orders, max_days, "
        "max_recordings, max_file_bytes\n"
        "    descriptor = json.loads((corpus_root / corpus_path).read_text(encoding='utf-8'))\n"
        "    Path(os.environ['NODETRUST_TEST_TIMELINE_INVOCATION']).write_text(\n"
        "        json.dumps({'invoked': True}), encoding='utf-8')\n"
        "    variant = os.environ['NODETRUST_TEST_TIMELINE_VARIANT']\n"
        "    ordered_dates = sorted(run_ids)\n"
        "    aggregate_status = ('completed' if variant.startswith('completed-') "
        "or variant in {'noncanonical-bytes', 'detached-bytes', "
        "'malformed-list-coverage'} else 'incomplete')\n"
        "    result_dates = ordered_dates if aggregate_status == 'completed' else ordered_dates[:4]\n"
        "    statuses = ['completed'] * len(result_dates)\n"
        "    if variant == 'completed-with-incomplete-day':\n"
        "        statuses[-1] = 'incomplete'\n"
        "    elif variant == 'incomplete-not-final':\n"
        "        statuses[1] = 'incomplete'\n"
        "    elif variant == 'incomplete-multiple':\n"
        "        statuses[1] = statuses[-1] = 'incomplete'\n"
        "    elif variant == 'incomplete-without-recording-miss':\n"
        "        statuses[-1] = 'incomplete'\n"
        "    capture_ids = {item['simulated_date']: item['capture_run_id'] "
        "for item in descriptor['days']}\n"
        "    missing = 'sha256:' + 'f' * 64\n"
        "    results = []\n"
        "    for index, (simulated_date, day_status) in enumerate(zip(result_dates, statuses, strict=True)):\n"
        "        failures = ([] if day_status == 'completed' else "
        "[{'code': 'recording_miss', 'missing_request_hash': missing}])\n"
        "        coverage = {'status': ('complete' if day_status == 'completed' else 'incomplete'), "
        "'missing_request_hashes': ([] if day_status == 'completed' else [missing])}\n"
        "        if variant == 'malformed-list-coverage' and index == 0:\n"
        "            coverage = [{'scope': 'recordings', 'status': 'complete', "
        "'available_requests': 1, 'total_requests': 1}, 'malformed']\n"
        "        if variant == 'incomplete-without-recording-miss' and index == len(result_dates) - 1:\n"
        "            coverage = [{'scope': 'recordings', 'status': 'incomplete', "
        "'available_requests': 0, 'total_requests': 1}]\n"
        "            failures = [{'code': 'source_unavailable'}]\n"
        "        artifact = {'coverage': coverage, 'failure_categories': failures, "
        "'status': day_status, "
        "'typed_input': {'simulated_date': simulated_date.isoformat()}}\n"
        "        semantic_bytes = rfc8785.dumps(artifact)\n"
        "        if variant == 'noncanonical-bytes' and index == 0:\n"
        "            semantic_bytes = json.dumps(artifact, indent=2).encode()\n"
        "        elif variant == 'detached-bytes' and index == 0:\n"
        "            semantic_bytes = rfc8785.dumps({**artifact, 'detached': True})\n"
        "        digest = 'sha256:' + hashlib.sha256(semantic_bytes).hexdigest()\n"
        "        results.append(nodetrust_simulation.ReplayResult(\n"
        "            envelope=nodetrust_simulation.RunEnvelope(\n"
        "                run_id=run_ids[simulated_date], mode='replay',\n"
        "                replay_of=UUID(capture_ids[simulated_date.isoformat()]),\n"
        "                status=day_status, semantic_digest=digest),\n"
        "            semantic_artifact=artifact, semantic_bytes=semantic_bytes,\n"
        "            semantic_digest=digest, request_hashes=()),\n"
        "        )\n"
        "    next_date = None if aggregate_status == 'completed' else result_dates[-1]\n"
        "    return nodetrust_simulation.ReplayTimelineResult(\n"
        "        status=aggregate_status, corpus_digest=descriptor['corpus_digest'],\n"
        "        day_results=tuple(results), next_uncommitted_date=next_date)\n"
        "nodetrust_simulation.invoke_file_timeline = _invoke\n",
        encoding="utf-8",
    )
    return invocation_path, forbidden_path, {
        "PYTHONPATH": str(site_directory),
        "NODETRUST_TEST_TIMELINE_INVOCATION": str(invocation_path),
        "NODETRUST_TEST_FORBIDDEN_CAPABILITY": str(forbidden_path),
    }


def _closed_environment(overrides: Mapping[str, str]) -> dict[str, str]:
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("NODETRUST_")
    }
    environment.update(overrides)
    return environment


def _run_cli(
    files: _TimelineFiles,
    *,
    environment: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    executable = shutil.which("nodetrust")
    assert executable is not None, "the installed nodetrust console script is required"
    return subprocess.run(
        [
            executable,
            "replay",
            "--scenario",
            SCENARIO_ID,
            "--days",
            str(DAY_COUNT),
            "--config",
            str(files.config_path),
        ],
        cwd=REPOSITORY_ROOT,
        env=_closed_environment(environment),
        capture_output=True,
        text=True,
        check=False,
        timeout=8,
    )


def _timeline_environment(
    files: _TimelineFiles,
    site_environment: Mapping[str, str],
    *,
    variant: str,
    recordings_root: Path | None = None,
    checkpoints_root: Path | None = None,
    max_recordings: int = MAX_RECORDINGS,
) -> dict[str, str]:
    return {
        **site_environment,
        "NODETRUST_API_BASE_URL": "http://127.0.0.1:9",
        "NODETRUST_REPLAY_SCENARIO_ROOT": str(files.corpus_root),
        "NODETRUST_REPLAY_RECORDINGS_ROOT": str(recordings_root or files.recordings_root),
        "NODETRUST_REPLAY_CHECKPOINTS_ROOT": str(
            checkpoints_root or files.checkpoints_root
        ),
        "NODETRUST_REPLAY_MAX_FILE_BYTES": str(MAX_FILE_BYTES),
        "NODETRUST_REPLAY_MAX_RECORDINGS": str(max_recordings),
        "NODETRUST_TEST_TIMELINE_VARIANT": variant,
    }


def _assert_safe_rejection(
    result: subprocess.CompletedProcess[str],
    *,
    tmp_path: Path,
    forbidden_path: Path,
) -> str:
    assert result.returncode != 0, "the installed replay boundary accepted forged observations"
    assert result.stdout == ""
    assert not forbidden_path.exists(), "replay resolved a forbidden live capability"
    combined = f"{result.stdout}\n{result.stderr}"
    assert "traceback" not in combined.lower()
    assert str(tmp_path) not in combined
    return combined.lower()


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param(
            "completed-with-incomplete-day",
            id="completed-aggregate-containing-an-incomplete-day",
        ),
        pytest.param(
            "incomplete-no-incomplete-day",
            id="incomplete-aggregate-with-only-completed-days",
        ),
        pytest.param(
            "incomplete-not-final",
            id="incomplete-day-before-the-final-result",
        ),
        pytest.param(
            "incomplete-multiple",
            id="multiple-incomplete-days-in-one-prefix",
        ),
    ],
)
def test_installed_replay_rejects_a_contradictory_timeline_status_sequence(
    tmp_path: Path,
    variant: str,
) -> None:
    files = _timeline_files(tmp_path)
    invocation_path, forbidden_path, site_environment = _install_adversarial_timeline(
        tmp_path
    )

    result = _run_cli(
        files,
        environment=_timeline_environment(
            files,
            site_environment,
            variant=variant,
        ),
    )

    assert invocation_path.is_file(), "the adversarial result did not reach projection"
    _assert_safe_rejection(result, tmp_path=tmp_path, forbidden_path=forbidden_path)


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param("noncanonical-bytes", id="semantically-equal-but-noncanonical-bytes"),
        pytest.param("detached-bytes", id="canonical-bytes-for-a-different-artifact"),
    ],
)
def test_installed_replay_rejects_semantic_bytes_not_canonical_for_the_artifact(
    tmp_path: Path,
    variant: str,
) -> None:
    files = _timeline_files(tmp_path)
    invocation_path, forbidden_path, site_environment = _install_adversarial_timeline(
        tmp_path
    )

    result = _run_cli(
        files,
        environment=_timeline_environment(
            files,
            site_environment,
            variant=variant,
        ),
    )

    assert invocation_path.is_file(), "the adversarial result did not reach projection"
    _assert_safe_rejection(result, tmp_path=tmp_path, forbidden_path=forbidden_path)


def test_installed_replay_rejects_a_consistently_forged_selected_config_hash_before_invocation(
    tmp_path: Path,
) -> None:
    files = _timeline_files(tmp_path)
    forged_hash = "f" * 64
    retained_config = json.loads(files.config_path.read_text(encoding="utf-8"))
    retained_config["config_hash"] = forged_hash
    descriptor = deepcopy(files.descriptor)
    raw_days = cast(list[dict[str, object]], descriptor["days"])
    for day in raw_days:
        run_input = cast(dict[str, object], day["run_input"])
        run_input["config_hash"] = f"sha256:{forged_hash}"
    descriptor["corpus_digest"] = _identity(
        [cast(dict[str, object], day["run_input"]) for day in raw_days]
    )
    _write_json(files.config_path, retained_config)
    _write_json(files.descriptor_path, descriptor)
    invocation_path, forbidden_path, site_environment = _install_adversarial_timeline(
        tmp_path
    )

    result = _run_cli(
        files,
        environment=_timeline_environment(
            files,
            site_environment,
            variant="completed-valid",
        ),
    )

    error = _assert_safe_rejection(
        result,
        tmp_path=tmp_path,
        forbidden_path=forbidden_path,
    )
    assert not invocation_path.exists(), "a forged selected config reached timeline replay"
    assert "config" in error
    assert "hash" in error or "identity" in error


@pytest.mark.parametrize(
    ("mutate_descriptor", "max_recordings", "expected_terms"),
    [
        pytest.param(
            lambda descriptor: descriptor.__setitem__("unexpected", True),
            MAX_RECORDINGS,
            ("descriptor", "closed"),
            id="invalid-descriptor-before-unrelated-roots",
        ),
        pytest.param(
            lambda descriptor: None,
            10_001,
            ("recordings", "bound"),
            id="recording-bound-before-unrelated-roots",
        ),
    ],
)
def test_installed_replay_validates_closed_inputs_before_resolving_unrelated_roots(
    tmp_path: Path,
    mutate_descriptor: Callable[[dict[str, object]], None],
    max_recordings: int,
    expected_terms: tuple[str, ...],
) -> None:
    files = _timeline_files(tmp_path)
    descriptor = deepcopy(files.descriptor)
    mutate_descriptor(descriptor)
    _write_json(files.descriptor_path, descriptor)
    invocation_path, forbidden_path, site_environment = _install_adversarial_timeline(
        tmp_path
    )
    unavailable_recordings = tmp_path / "credential-material-never-emit-recordings"
    unavailable_checkpoints = tmp_path / "credential-material-never-emit-checkpoints"

    result = _run_cli(
        files,
        environment=_timeline_environment(
            files,
            site_environment,
            variant="completed-valid",
            recordings_root=unavailable_recordings,
            checkpoints_root=unavailable_checkpoints,
            max_recordings=max_recordings,
        ),
    )

    error = _assert_safe_rejection(
        result,
        tmp_path=tmp_path,
        forbidden_path=forbidden_path,
    )
    assert not invocation_path.exists(), "an invalid closed input reached timeline replay"
    assert all(term in error for term in expected_terms)
    assert "credential-material-never-emit" not in error


@pytest.mark.parametrize(
    ("variant", "expected_terms"),
    [
        pytest.param(
            "malformed-list-coverage",
            ("coverage",),
            id="malformed-real-list-shaped-coverage",
        ),
        pytest.param(
            "incomplete-without-recording-miss",
            ("recording", "miss"),
            id="incomplete-day-without-an-exact-recording-miss",
        ),
    ],
)
def test_installed_replay_rejects_unattested_or_malformed_day_coverage(
    tmp_path: Path,
    variant: str,
    expected_terms: tuple[str, ...],
) -> None:
    files = _timeline_files(tmp_path)
    invocation_path, forbidden_path, site_environment = _install_adversarial_timeline(
        tmp_path
    )

    result = _run_cli(
        files,
        environment=_timeline_environment(
            files,
            site_environment,
            variant=variant,
        ),
    )

    assert invocation_path.is_file(), "the adversarial result did not reach projection"
    error = _assert_safe_rejection(
        result,
        tmp_path=tmp_path,
        forbidden_path=forbidden_path,
    )
    assert all(term in error for term in expected_terms)
