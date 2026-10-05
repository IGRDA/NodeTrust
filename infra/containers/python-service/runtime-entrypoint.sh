#!/bin/sh
set -eu

case "${1:-}" in
    nodetrust-api)
        if [ "${NODETRUST_API_DATABASE_PASSWORD+x}" = "x" ]; then
            printf '%s\n' "NODETRUST_API_DATABASE_PASSWORD is forbidden" >&2
            exit 1
        fi

        api_password_path=/run/secrets/nodetrust_api_database_password
        if [ -e "$api_password_path" ]; then
            api_database_url="$(python - "$api_password_path" <<'PY'
from pathlib import Path
import sys
from urllib.parse import quote

password_bytes = Path(sys.argv[1]).read_bytes()
if not password_bytes:
    raise SystemExit("API database secret must be non-empty")
if b"\n" in password_bytes or b"\r" in password_bytes:
    raise SystemExit("API database secret must be a single line")
try:
    password = password_bytes.decode("utf-8")
except UnicodeDecodeError as error:
    raise SystemExit("API database secret must be UTF-8") from error

print(f"postgresql://nodetrust_api:{quote(password, safe='')}@postgres:5432/nodetrust")
PY
)" || {
                printf '%s\n' "API database secret is invalid" >&2
                exit 1
            }
            export NODETRUST_DATABASE_URL="$api_database_url"
        else
            : "${NODETRUST_DATABASE_URL:?NODETRUST_DATABASE_URL is required}"
        fi
        ;;
    nodetrust-planner)
        : "${NODETRUST_PLANNER_DATABASE_URL:?NODETRUST_PLANNER_DATABASE_URL is required}"
        export NODETRUST_DATABASE_URL="${NODETRUST_PLANNER_DATABASE_URL}"
        ;;
    nodetrust-committer)
        : "${NODETRUST_COMMITTER_DATABASE_URL:?NODETRUST_COMMITTER_DATABASE_URL is required}"
        export NODETRUST_DATABASE_URL="${NODETRUST_COMMITTER_DATABASE_URL}"
        ;;
    nodetrust-projector)
        : "${NODETRUST_PROJECTOR_DATABASE_URL:?NODETRUST_PROJECTOR_DATABASE_URL is required}"
        export NODETRUST_DATABASE_URL="${NODETRUST_PROJECTOR_DATABASE_URL}"
        ;;
esac

exec "$@"
