#!/bin/sh
# OPS-003 / OPS-005: apply the accepted immutable storage migration chain.
set -eu

migrations_dir=${NODETRUST_MIGRATIONS_DIR:-/opt/nodetrust/migrations}

if [ ! -d "$migrations_dir" ]; then
    echo "migration directory is unavailable" >&2
    exit 1
fi

migration_0001_sha=eeeb4cc4772e174aaca724222f6a4ec5e5dc0a57d7aa158d9a0728d4de399e26
migration_0002_sha=d12b4cdfd5582b9c47091995c79480045ea15a3d7647d804cef7151f2c148c99
migration_0003_sha=64f407f4c277b0138c18f18d53b9bd4bcde450dcee8dfe9b4ab0c79ddb1e838e
migration_0004_sha=fd181d9103a46a6c2fc0e503337a436b67310dd9001a1618d3f01e4e2a790cfa
migration_0005_sha=0b1617e4687fab75801a232cff4383c98e4db68db95b04d1c11c834616a4dd48
migration_0006_sha=a7744abae629efe7a4c9e9d5d2284558a8486f6142b851c2e9b344704a4b9200
migration_0007_sha=0941bbdedfd9bb7e2daf9c8d8ee1779b1ea13f859aa0c395511d6d551a03bbe0
migration_0008_sha=e62e1927c0fb346d8387a398f6db2b47a2db79cc1b47527fe1789d87c1b2d667
migration_0009_sha=9090dc486c9d3eddc805f95795fe30fc7d62df9460311871d929481c1c19943d
migration_0010_sha=91918e1c0d1ea324d89c133b80f924bd7013f8f853829fa38728274add746eaf
migration_0011_sha=8ad8fae2f6886f543eaf60a8abf392bc7085775cc1af0195aa0d7aa319b7d799
migration_0012_sha=c0c45fb254dffee3c4eecd5fe8ec421286e03d077f42875a7bb40b969ecb5929
migration_0013_sha=6bf1314e9526caed4f574fd67e0ae345a6e3cfa338f1d295753c9df73c95bb35
migration_0014_sha=598bf6bfeb60b4aa35ad8cef003bfad6c2f1238b5fee0b48284c8c0638348270

# Validate the complete directory before opening psql. This keeps changed or
# unapproved SQL outside the database boundary entirely.
actual_migration_count=0
for migration_path in "$migrations_dir"/*.sql; do
    if [ ! -f "$migration_path" ]; then
        echo "accepted SQL migration set is incomplete" >&2
        exit 1
    fi

    migration_name=${migration_path##*/}
    case "$migration_name" in
        0001_contract_spine.sql) expected_sha256=$migration_0001_sha ;;
        0002_m1_knowledge.sql) expected_sha256=$migration_0002_sha ;;
        0003_m1_delta_history.sql) expected_sha256=$migration_0003_sha ;;
        0004_m1_read_models.sql) expected_sha256=$migration_0004_sha ;;
        0005_api_projection_parity.sql) expected_sha256=$migration_0005_sha ;;
        0006_completed_run_citation_projection.sql) expected_sha256=$migration_0006_sha ;;
        0007_api_role_read_boundary.sql) expected_sha256=$migration_0007_sha ;;
        0008_authoritative_migration_recovery.sql) expected_sha256=$migration_0008_sha ;;
        0009_citation_content_projection.sql) expected_sha256=$migration_0009_sha ;;
        0010_m1_artifact_assembly_input.sql) expected_sha256=$migration_0010_sha ;;
        0011_citation_chain_index.sql) expected_sha256=$migration_0011_sha ;;
        0012_governed_evidence_deletion_boundary.sql) expected_sha256=$migration_0012_sha ;;
        0013_governed_evidence_deletion_transaction.sql) expected_sha256=$migration_0013_sha ;;
        0014_experiment_registry.sql) expected_sha256=$migration_0014_sha ;;
        *)
            echo "unapproved SQL migration: $migration_name" >&2
            exit 1
            ;;
    esac

    migration_sha256=$(sha256sum "$migration_path")
    migration_sha256=${migration_sha256%% *}
    if [ "$migration_sha256" != "$expected_sha256" ]; then
        echo "migration identity mismatch: $migration_name" >&2
        exit 1
    fi
    actual_migration_count=$((actual_migration_count + 1))
done

if [ "$actual_migration_count" -ne 14 ]; then
    echo "accepted SQL migration set is incomplete" >&2
    exit 1
fi

emit_migration() {
    apply_flag=$1
    migration_name=$2
    migration_sha256=$3
    printf '%s\n' "\\if :$apply_flag"
    printf '%s\n' "    \\echo Applying: $migration_name"
    printf '%s\n' "    \\ir $migrations_dir/$migration_name"
    printf '%s\n' "    INSERT INTO public.nodetrust_schema_migrations (version, sha256) VALUES ('$migration_name', '$migration_sha256');"
    printf '%s\n' '\endif'
}

{
    printf '%s\n' '\set ON_ERROR_STOP on'
    printf '%s\n' 'SELECT pg_catalog.pg_advisory_xact_lock(5641496753527891025);'
    printf '%s\n' 'CREATE TABLE IF NOT EXISTS public.nodetrust_schema_migrations ('
    printf '%s\n' '    version text PRIMARY KEY,'
    printf '%s\n' "    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),"
    printf '%s\n' '    applied_at timestamp with time zone NOT NULL DEFAULT statement_timestamp()'
    printf '%s\n' ');'
    printf '%s\n' 'CREATE TEMP TABLE pg_temp.nodetrust_expected_migrations ('
    printf '%s\n' '    ordinal integer PRIMARY KEY,'
    printf '%s\n' '    version text UNIQUE NOT NULL,'
    printf '%s\n' "    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$')"
    printf '%s\n' ') ON COMMIT DROP;'
    printf '%s\n' 'INSERT INTO pg_temp.nodetrust_expected_migrations (ordinal, version, sha256) VALUES'
    printf '%s\n' "    (1, '0001_contract_spine.sql', '$migration_0001_sha'),"
    printf '%s\n' "    (2, '0002_m1_knowledge.sql', '$migration_0002_sha'),"
    printf '%s\n' "    (3, '0003_m1_delta_history.sql', '$migration_0003_sha'),"
    printf '%s\n' "    (4, '0004_m1_read_models.sql', '$migration_0004_sha'),"
    printf '%s\n' "    (5, '0005_api_projection_parity.sql', '$migration_0005_sha'),"
    printf '%s\n' "    (6, '0006_completed_run_citation_projection.sql', '$migration_0006_sha'),"
    printf '%s\n' "    (7, '0007_api_role_read_boundary.sql', '$migration_0007_sha'),"
    printf '%s\n' "    (8, '0008_authoritative_migration_recovery.sql', '$migration_0008_sha'),"
    printf '%s\n' "    (9, '0009_citation_content_projection.sql', '$migration_0009_sha'),"
    printf '%s\n' "    (10, '0010_m1_artifact_assembly_input.sql', '$migration_0010_sha'),"
    printf '%s\n' "    (11, '0011_citation_chain_index.sql', '$migration_0011_sha'),"
    printf '%s\n' "    (12, '0012_governed_evidence_deletion_boundary.sql', '$migration_0012_sha'),"
    printf '%s\n' "    (13, '0013_governed_evidence_deletion_transaction.sql', '$migration_0013_sha'),"
    printf '%s\n' "    (14, '0014_experiment_registry.sql', '$migration_0014_sha');"
    printf '%s\n' 'WITH applied AS ('
    printf '%s\n' '    SELECT row_number() OVER (ORDER BY version)::integer AS ordinal, version, sha256'
    printf '%s\n' '    FROM public.nodetrust_schema_migrations'
    printf '%s\n' '), history AS ('
    printf '%s\n' '    SELECT'
    printf '%s\n' '        (SELECT count(*) FROM applied) <= (SELECT count(*) FROM pg_temp.nodetrust_expected_migrations)'
    printf '%s\n' '        AND NOT EXISTS ('
    printf '%s\n' '            SELECT 1'
    printf '%s\n' '            FROM applied AS actual'
    printf '%s\n' '            LEFT JOIN pg_temp.nodetrust_expected_migrations AS expected USING (ordinal)'
    printf '%s\n' '            WHERE expected.version IS NULL'
    printf '%s\n' '               OR actual.version <> expected.version'
    printf '%s\n' '               OR actual.sha256 <> expected.sha256'
    printf '%s\n' '        ) AS valid,'
    printf '%s\n' '        (SELECT count(*)::integer FROM applied) AS applied_count'
    printf '%s\n' ')'
    printf '%s\n' 'SELECT valid AS migration_history_valid,'
    printf '%s\n' '       applied_count < 1 AS apply_0001,'
    printf '%s\n' '       applied_count < 2 AS apply_0002,'
    printf '%s\n' '       applied_count < 3 AS apply_0003,'
    printf '%s\n' '       applied_count < 4 AS apply_0004,'
    printf '%s\n' '       applied_count < 5 AS apply_0005,'
    printf '%s\n' '       applied_count < 6 AS apply_0006,'
    printf '%s\n' '       applied_count < 7 AS apply_0007,'
    printf '%s\n' '       applied_count < 8 AS apply_0008,'
    printf '%s\n' '       applied_count < 9 AS apply_0009,'
    printf '%s\n' '       applied_count < 10 AS apply_0010,'
    printf '%s\n' '       applied_count < 11 AS apply_0011,'
    printf '%s\n' '       applied_count < 12 AS apply_0012,'
    printf '%s\n' '       applied_count < 13 AS apply_0013,'
    printf '%s\n' '       applied_count < 14 AS apply_0014'
    printf '%s\n' 'FROM history \gset'
    printf '%s\n' '\if :migration_history_valid'
    printf '%s\n' '\else'
    printf '%s\n' '    \echo Refusing migration history that is not the accepted prefix'
    printf '%s\n' '    \quit 3'
    printf '%s\n' '\endif'

    emit_migration apply_0001 0001_contract_spine.sql "$migration_0001_sha"
    emit_migration apply_0002 0002_m1_knowledge.sql "$migration_0002_sha"
    emit_migration apply_0003 0003_m1_delta_history.sql "$migration_0003_sha"
    emit_migration apply_0004 0004_m1_read_models.sql "$migration_0004_sha"
    emit_migration apply_0005 0005_api_projection_parity.sql "$migration_0005_sha"
    emit_migration apply_0006 0006_completed_run_citation_projection.sql "$migration_0006_sha"
    emit_migration apply_0007 0007_api_role_read_boundary.sql "$migration_0007_sha"
    emit_migration apply_0008 0008_authoritative_migration_recovery.sql "$migration_0008_sha"
    emit_migration apply_0009 0009_citation_content_projection.sql "$migration_0009_sha"
    emit_migration apply_0010 0010_m1_artifact_assembly_input.sql "$migration_0010_sha"
    emit_migration apply_0011 0011_citation_chain_index.sql "$migration_0011_sha"
    emit_migration apply_0012 0012_governed_evidence_deletion_boundary.sql "$migration_0012_sha"
    emit_migration apply_0013 0013_governed_evidence_deletion_transaction.sql "$migration_0013_sha"
    emit_migration apply_0014 0014_experiment_registry.sql "$migration_0014_sha"
} | psql --no-psqlrc --single-transaction
