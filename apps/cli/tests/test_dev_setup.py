"""Fresh setup orders migrations before readiness and keeps credentials local."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from nodetrust_cli import dev


@pytest.fixture
def private_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / '.dev-secrets'
    monkeypatch.setattr(dev, '_SECRETS_DIRECTORY', directory)
    monkeypatch.setattr(dev, '_ENVIRONMENT_FILE', directory / 'env')
    return directory


def test_credentials_are_stable_private_and_symlink_safe(private_directory: Path) -> None:
    path = dev.ensure_dev_secrets()
    original = path.read_bytes()
    path.chmod(0o644)
    assert dev.ensure_dev_secrets().read_bytes() == original
    assert path.stat().st_mode & 0o777 == 0o600
    assert private_directory.stat().st_mode & 0o777 == 0o700
    target = private_directory / 'elsewhere'
    path.rename(target)
    path.symlink_to(target)
    with pytest.raises(dev.DevCommandError, match='non-symlink'):
        dev.ensure_dev_secrets()
    assert target.read_bytes() == original


def test_secret_directory_cannot_redirect_writes(private_directory: Path) -> None:
    target = private_directory.parent / 'elsewhere'
    target.mkdir()
    private_directory.symlink_to(target, target_is_directory=True)
    with pytest.raises(dev.DevCommandError, match='symlink'):
        dev.ensure_dev_secrets()
    assert not list(target.iterdir())


def test_up_migrates_before_api_and_waits_for_readiness(
    private_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[object] = []
    compose = Mock(side_effect=lambda arguments, **kwargs: events.append(arguments))
    migrate = Mock(side_effect=lambda **kwargs: events.append('migrate'))
    monkeypatch.setattr(dev, '_compose', compose)
    monkeypatch.setattr(dev, '_migrate', migrate)
    environment = {'NODETRUST_DEV_WEB_PORT': '15149'}
    result = dev.dev_up(environment=environment)
    assert events == [
        ('up', '--detach', '--wait', '--wait-timeout', '120', 'postgres'),
        'migrate',
        ('up', '--detach', '--build', '--wait', '--wait-timeout', '120', 'api', 'web'),
    ]
    assert result['status'] == 'ready'
    assert result['web_url'] == 'http://localhost:15149'


def test_failed_migration_does_not_start_api(
    private_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compose = Mock()
    monkeypatch.setattr(dev, '_compose', compose)
    monkeypatch.setattr(dev, '_migrate', Mock(side_effect=dev.DevCommandError('failed')))
    with pytest.raises(dev.DevCommandError):
        dev.dev_up(environment={})
    assert compose.call_count == 1


@pytest.mark.parametrize('port', ['0', '65536', 'invalid', '8000'])
def test_bad_or_conflicting_ports_rejected_before_compose(
    private_directory: Path, monkeypatch: pytest.MonkeyPatch, port: str
) -> None:
    compose = Mock()
    monkeypatch.setattr(dev, '_compose', compose)
    with pytest.raises(dev.DevCommandError):
        dev.dev_up(environment={'NODETRUST_DEV_POSTGRES_PORT': port})
    compose.assert_not_called()


def test_compose_uses_generated_secrets_and_does_not_echo_diagnostics(
    private_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = dev.ensure_dev_secrets()
    secret = dev._read_dev_environment(path)['POSTGRES_PASSWORD']
    run = Mock(return_value=subprocess.CompletedProcess([], 1, '', secret))
    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(dev.DevCommandError) as error:
        dev._compose(('up',), env_file=path, environment={
            'PATH': os.defpath, 'POSTGRES_PASSWORD': 'unrelated-stack',
            'COMPOSE_PROFILES': 'local-live',
        })
    assert secret not in str(error.value)
    assert run.call_args.kwargs['env']['POSTGRES_PASSWORD'] == secret
    assert 'COMPOSE_PROFILES' not in run.call_args.kwargs['env']
