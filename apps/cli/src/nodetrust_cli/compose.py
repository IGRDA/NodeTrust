"""Read-only Compose configuration preflight.

This module intentionally does not use Docker or Compose.  It recognizes the
small, closed subset of a Compose document needed to report whether the
operator-owned configuration variables are present, without resolving any of
their values.
"""

from __future__ import annotations

import re
import stat
from collections.abc import Mapping
from pathlib import Path

_MAX_COMPOSE_BYTES = 1_048_576
_REQUIRED_INTERPOLATION = re.compile(r"\$\{([A-Z][A-Z0-9_]*):\?[^{}]*\}")
_SERVICE_SECTION = re.compile(r"^services:\s*(?:#.*)?$")
_SERVICE_ENTRY = re.compile(r"^\s+[-.A-Za-z0-9_]+:\s*(?:#.*)?$")
_ENV_FILE = re.compile(r"^\s*env_file\s*:\s*(?P<value>.*?)\s*(?:#.*)?$")


def _missing_capabilities(names: list[str]) -> dict[str, list[str]]:
    """Group each missing requirement into one deterministic operator capability.

    This deliberately has no generic environment fallback.  Adding a required
    Compose interpolation without assigning the capability it establishes is a
    configuration-contract error, not actionable operator guidance.
    """

    grouped: dict[str, list[str]] = {}
    for name in names:
        category = _capability_for_required_variable(name)
        if category is None:
            raise ValueError("required Compose variable has no capability category")
        grouped.setdefault(category, []).append(name)
    return {
        category: sorted(category_names)
        for category, category_names in sorted(grouped.items())
    }


def _capability_for_required_variable(name: str) -> str | None:
    """Return the one non-secret operator capability established by ``name``."""

    if name.startswith("LANGFUSE_") or name == "NEO4J_AUTH":
        return "observability"
    if name == "POSTGRES_PASSWORD" or (
        name.startswith("NODETRUST_")
        and ("DATABASE_PASSWORD" in name or "GRAPH_PASSWORD" in name)
    ):
        return "database"
    if name.startswith("NODETRUST_REPLAY_"):
        return "replay"
    if name.startswith("NODETRUST_RUN_CONFIG"):
        return "run_configuration"
    if name.startswith("NODETRUST_SIGNING_KEY"):
        return "signing"
    if name.startswith("NODETRUST_RECOVERY_") or name.startswith("NODETRUST_GCS_RECOVERY_"):
        return "recovery"
    if name.startswith("NODETRUST_") and (
        name.endswith("_API_KEY")
        or name.endswith("_PROVIDER")
        or "MODEL_ENDPOINT_ALLOWLIST" in name
    ):
        return "model"
    return None


def compose_preflight(
    tokens: tuple[str, ...],
    *,
    environment: Mapping[str, str],
) -> tuple[int, dict[str, object]]:
    """Return a credential-safe local configuration observation.

    Values from ``environment`` are used only to determine whether a declared
    required variable is nonblank.  They are never placed in the result.
    """

    compose_file = _parse_command(tokens)
    if compose_file is None:
        return 2, _rejected_payload()

    try:
        document = _read_compose_file(compose_file)
        declared_names = _validate_document(document)
    except (OSError, UnicodeError, ValueError):
        return 2, _rejected_payload()

    missing = sorted(
        name
        for name in declared_names
        if not environment.get(name, "").strip()
    )
    if missing:
        try:
            missing_capabilities = _missing_capabilities(missing)
        except ValueError:
            return 2, _rejected_payload()
        return 1, {
            "kind": "compose_preflight",
            "missing": missing_capabilities,
            "options": [
                {
                    "action": "configure_missing_environment",
                    "variables": missing,
                }
            ],
            "gcs_recovery": "configured",
            "service_interaction": "none",
            "status": "incomplete",
        }
    return 0, {
        "kind": "compose_preflight",
        "missing": {},
        "options": [{"action": "verify_gcs_primary_recovery"}],
        "gcs_recovery": "configured",
        "service_interaction": "none",
        "status": "configured",
    }


def _parse_command(tokens: tuple[str, ...]) -> Path | None:
    if len(tokens) != 3 or tokens[0] != "preflight" or tokens[1] != "--compose-file":
        return None
    raw_path = tokens[2]
    if not raw_path.strip() or "\x00" in raw_path:
        return None
    return Path(raw_path)


def _read_compose_file(compose_file: Path) -> str:
    """Read one bounded regular file without following a symlink."""

    if compose_file.is_symlink():
        raise ValueError("compose file must not be a symlink")
    file_stat = compose_file.stat()
    if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > _MAX_COMPOSE_BYTES:
        raise ValueError("compose file is not a bounded regular file")
    return compose_file.read_text(encoding="utf-8")


def _validate_document(document: str) -> frozenset[str]:
    """Validate the safely inspectable Compose subset and find required names."""

    if "\x00" in document:
        raise ValueError("compose document contains a null byte")
    lines = document.splitlines()
    services_index = next(
        (index for index, line in enumerate(lines) if _SERVICE_SECTION.fullmatch(line)),
        None,
    )
    if services_index is None:
        raise ValueError("compose document has no service mapping")
    following_lines = lines[services_index + 1 :]
    if not any(_SERVICE_ENTRY.fullmatch(line) for line in following_lines):
        raise ValueError("compose services are not a mapping")
    for line in lines:
        env_file = _ENV_FILE.fullmatch(line)
        if env_file is not None and _unsafe_env_file(env_file.group("value")):
            raise ValueError("compose env_file leaves its root")
    return frozenset(_REQUIRED_INTERPOLATION.findall(document))


def _unsafe_env_file(value: str) -> bool:
    """Reject absolute or parent-traversing ``env_file`` forms without reading them."""

    normalized = value.strip().strip("\"'")
    if not normalized:
        return True
    candidate = Path(normalized)
    return candidate.is_absolute() or ".." in candidate.parts


def _rejected_payload() -> dict[str, object]:
    return {
        "kind": "compose_preflight",
        "missing": {},
        "options": [{"action": "repair_compose_file"}],
        "gcs_recovery": "configured",
        "service_interaction": "none",
        "status": "rejected",
    }
