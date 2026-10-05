"""Credential-free local MVP Compose lifecycle."""

from __future__ import annotations

import os
import secrets
import stat
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from urllib.parse import quote

_ROOT = Path(__file__).resolve().parents[4]
_SECRETS_DIRECTORY = _ROOT / ".dev-secrets"
_ENVIRONMENT_FILE = _SECRETS_DIRECTORY / "env"
_COMPOSE_FILE = _ROOT / "compose.dev.yaml"


class DevCommandError(RuntimeError):
    """A local-only development operation could not be completed."""


def ensure_dev_secrets() -> Path:
    """Create stable, local-only passwords without accepting operator credentials."""

    try:
        if _SECRETS_DIRECTORY.is_symlink():
            raise DevCommandError("local development secrets directory cannot be a symlink")
        _SECRETS_DIRECTORY.mkdir(mode=0o700, exist_ok=True)
        _SECRETS_DIRECTORY.chmod(0o700)
        if not _ENVIRONMENT_FILE.exists() and not _ENVIRONMENT_FILE.is_symlink():
            values = {
                "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
                "NODETRUST_DEV_API_PASSWORD": secrets.token_urlsafe(32),
            }
            payload = "".join(f"{key}={value}\n" for key, value in values.items())
            descriptor = os.open(_ENVIRONMENT_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(payload)
        metadata = _ENVIRONMENT_FILE.lstat()
        if not stat.S_ISREG(metadata.st_mode):
            raise DevCommandError("local development secrets must be a regular, non-symlink file")
        _ENVIRONMENT_FILE.chmod(0o600)
    except OSError as error:
        raise DevCommandError("cannot secure local development credentials") from error
    return _ENVIRONMENT_FILE


def dev_up(*, environment: Mapping[str, str] | None = None) -> Mapping[str, object]:
    """Start exactly the PostgreSQL, API, and web MVP services."""

    env_file = ensure_dev_secrets()
    ports = _dev_ports(environment)
    _compose(
        ("up", "--detach", "--wait", "--wait-timeout", "120", "postgres"),
        env_file=env_file,
        environment=environment,
    )
    _migrate(environment=environment)
    _compose(
        ("up", "--detach", "--build", "--wait", "--wait-timeout", "120", "api", "web"),
        env_file=env_file,
        environment=environment,
    )
    return {
        "profile": "dev",
        "services": ["postgres", "api", "web"],
        "status": "ready",
        "web_url": f"http://localhost:{ports['WEB']}",
        "api_url": f"http://localhost:{ports['API']}",
    }


def dev_down(*, environment: Mapping[str, str] | None = None) -> Mapping[str, object]:
    """Stop the local MVP profile without removing its reproducible data volume."""

    env_file = ensure_dev_secrets()
    _compose(("down",), env_file=env_file, environment=environment)
    return {"profile": "dev", "services": ["postgres", "api", "web"], "status": "stopped"}


def dev_migrate(*, environment: Mapping[str, str] | None = None) -> Mapping[str, object]:
    """Apply the normal migration ledger, then materialize the local API login role."""

    report = _migrate(environment=environment)
    _compose(("restart", "api"), env_file=ensure_dev_secrets(), environment=environment)
    return report


def _migrate(*, environment: Mapping[str, str] | None) -> Mapping[str, object]:
    values = _read_dev_environment(ensure_dev_secrets())
    port = _dev_ports(environment)["POSTGRES"]
    bootstrap_url = (
        "postgresql://nodetrust_bootstrap:"
        f"{quote(values['POSTGRES_PASSWORD'], safe='')}@127.0.0.1:{port}/nodetrust"
    )
    try:
        import nodetrust_storage
        import psycopg
        from psycopg import sql

        report = nodetrust_storage.apply_migrations(bootstrap_url)
        with psycopg.connect(bootstrap_url, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    sql.SQL(
                        "ALTER ROLE nodetrust_api WITH LOGIN NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}"
                    ).format(sql.Literal(values["NODETRUST_DEV_API_PASSWORD"]))
                )
    except Exception as error:
        raise DevCommandError("local migration or API role provisioning failed") from error
    return {
        "status": "applied" if report.applied_versions else "current",
        "applied_versions": list(report.applied_versions),
        "migration_count": len(report.existing_versions) + len(report.applied_versions),
        "database_url": f"postgresql://nodetrust_bootstrap@127.0.0.1:{port}/nodetrust",
    }


def _dev_ports(environment: Mapping[str, str] | None) -> dict[str, int]:
    values = os.environ if environment is None else environment
    ports: dict[str, int] = {}
    for service, default in (("POSTGRES", 55432), ("API", 8000), ("WEB", 5173)):
        name = f"NODETRUST_DEV_{service}_PORT"
        try:
            port = int(values.get(name, str(default)))
        except ValueError as error:
            raise DevCommandError(f"{name} must be a port between 1 and 65535") from error
        if not 1 <= port <= 65535:
            raise DevCommandError(f"{name} must be a port between 1 and 65535")
        ports[service] = port
    if len(set(ports.values())) != len(ports):
        raise DevCommandError("local development ports must be distinct")
    return ports


def _compose(
    arguments: Sequence[str], *, env_file: Path, environment: Mapping[str, str] | None
) -> None:
    command = (
        "docker",
        "compose",
        "--env-file",
        str(env_file),
        "-f",
        str(_COMPOSE_FILE),
        "--profile",
        "dev",
        *arguments,
    )
    values = dict(os.environ if environment is None else environment)
    # Compose's shell environment outranks --env-file. Keep migrations and containers
    # on the same generated credentials even when the caller has other stacks configured.
    values.update(_read_dev_environment(env_file))
    values.pop("COMPOSE_PROFILES", None)
    completed = subprocess.run(
        command,
        cwd=_ROOT,
        env=values,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode:
        # Compose diagnostics can interpolate environment values, including credentials.
        raise DevCommandError(
            "docker compose failed; check Docker, available ports, disk space and service logs"
        )


def _read_dev_environment(path: Path) -> Mapping[str, str]:
    try:
        pairs = tuple(line.partition("=") for line in path.read_text(encoding="utf-8").splitlines())
    except OSError as error:
        raise DevCommandError("local development secrets are unavailable") from error
    values = {key: value for key, separator, value in pairs if key and separator and value}
    if set(values) != {"POSTGRES_PASSWORD", "NODETRUST_DEV_API_PASSWORD"}:
        raise DevCommandError("local development secrets are malformed")
    return values


__all__ = ["DevCommandError", "dev_down", "dev_migrate", "dev_up", "ensure_dev_secrets"]
