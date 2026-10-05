#!/bin/sh
# OPS-003: turn migration-created capability roles into secret-backed login principals.
set -eu

read_secret() {
    secret_name=$1
    secret_path="/run/secrets/$secret_name"
    if [ ! -r "$secret_path" ]; then
        echo "required database password secret is unavailable: $secret_name" >&2
        exit 1
    fi
    secret_value=$(cat "$secret_path")
    if [ -z "$secret_value" ]; then
        echo "required database password secret is empty: $secret_name" >&2
        exit 1
    fi
    case "$secret_value" in
        *'
'*)
            echo "database password secret must contain exactly one line: $secret_name" >&2
            exit 1
            ;;
    esac
    printf %s "$secret_value"
}

api_password=$(read_secret nodetrust_api_database_password)
planner_password=$(read_secret nodetrust_planner_database_password)
committer_password=$(read_secret nodetrust_committer_database_password)
projector_password=$(read_secret nodetrust_projector_database_password)

psql \
    --no-psqlrc \
    --set=ON_ERROR_STOP=1 \
    --set=api_password="$api_password" \
    --set=planner_password="$planner_password" \
    --set=committer_password="$committer_password" \
    --set=projector_password="$projector_password" \
    <<'SQL'
ALTER ROLE nodetrust_api
    WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'api_password';
ALTER ROLE nodetrust_planner
    WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'planner_password';
ALTER ROLE nodetrust_committer
    WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'committer_password';
ALTER ROLE nodetrust_projector
    WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
    PASSWORD :'projector_password';
SQL
