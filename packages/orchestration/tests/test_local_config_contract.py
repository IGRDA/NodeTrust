"""Executable contract for secure local configuration defaults (CON-006)."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import tomllib
import unittest
from pathlib import Path, PurePosixPath
from typing import Mapping, cast

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
ENV_EXAMPLE = REPOSITORY_ROOT / ".env.example"
CAPABILITIES_CONFIG = REPOSITORY_ROOT / "configs/local/capabilities.toml"
COMPOSE_CONFIG = REPOSITORY_ROOT / "compose.yaml"

RECOVERY_CLI_ENV_NAMES = frozenset(
    {
        "NODETRUST_RECOVERY_DATABASE_URL",
        "NODETRUST_RECOVERY_ARTIFACT_ROOT",
        "NODETRUST_GCS_RECOVERY_PROJECT",
        "NODETRUST_GCS_RECOVERY_BUCKET",
        "NODETRUST_RESTORE_DATABASE_URL",
        "NODETRUST_RESTORE_ARTIFACT_ROOT",
        "NODETRUST_RECOVERY_GRAPH_URI",
        "NODETRUST_RECOVERY_GRAPH_USERNAME",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD",
        "NODETRUST_RECOVERY_GRAPH_DATABASE",
        "NODETRUST_RECOVERY_GRAPH_PROJECTION",
    }
)
DATABASE_ROLE_PASSWORD_BINDINGS = {
    "api": (
        None,
        "NODETRUST_API_DATABASE_PASSWORD_FILE",
    ),
    "planner": (
        "NODETRUST_PLANNER_DATABASE_PASSWORD",
        "NODETRUST_PLANNER_DATABASE_PASSWORD_FILE",
    ),
    "committer": (
        "NODETRUST_COMMITTER_DATABASE_PASSWORD",
        "NODETRUST_COMMITTER_DATABASE_PASSWORD_FILE",
    ),
    "projector": (
        "NODETRUST_PROJECTOR_DATABASE_PASSWORD",
        "NODETRUST_PROJECTOR_DATABASE_PASSWORD_FILE",
    ),
}
DATABASE_PASSWORD_FILE_ENV_NAMES = frozenset(
    file_name for _value_name, file_name in DATABASE_ROLE_PASSWORD_BINDINGS.values()
)
COMPOSE_ONLY_REQUIRED_ENV_NAMES = (
    frozenset(
        {
            "NODETRUST_SIGNING_KEY_PATH",
            "NODETRUST_GRAPH_PASSWORD",
        }
    )
    | DATABASE_PASSWORD_FILE_ENV_NAMES
)
OBSOLETE_CALLER_ATTESTATION_ENV_NAMES = frozenset(
    {
        "NODETRUST_PRIMARY_STORE_ID",
        "NODETRUST_CHECKPOINT_STORE_ID",
        "NODETRUST_CHECKPOINT_ENCRYPTION_REQUIRED",
        "NODETRUST_RECOVERY_ENCRYPTION_SECRET",
    }
)
COMPOSE_SECRET_ENV_NAMES = frozenset(
    {
        "POSTGRES_PASSWORD",
        "NEO4J_AUTH",
        "LANGFUSE_NEXTAUTH_SECRET",
        "LANGFUSE_SALT",
        "LANGFUSE_ENCRYPTION_KEY",
        "NODETRUST_PLANNER_DATABASE_PASSWORD",
        "NODETRUST_COMMITTER_DATABASE_PASSWORD",
        "NODETRUST_PROJECTOR_DATABASE_PASSWORD",
        "NODETRUST_GRAPH_PASSWORD",
        "NODETRUST_PLANNER_API_KEY",
        "NODETRUST_EXTRACTOR_API_KEY",
        "NODETRUST_JUDGE_API_KEY",
    }
)
MODEL_SECRET_ENV_NAMES = frozenset(
    {
        "NODETRUST_PLANNER_API_KEY",
        "NODETRUST_EXTRACTOR_API_KEY",
        "NODETRUST_JUDGE_API_KEY",
    }
)
LEGACY_SHARED_MODEL_SECRET_ENV_NAMES = frozenset(
    {
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
    }
)
MODEL_SECRET_BINDINGS = {
    "planner": "NODETRUST_PLANNER_API_KEY",
    "research-worker": "NODETRUST_EXTRACTOR_API_KEY",
    "committer": "NODETRUST_JUDGE_API_KEY",
}
RECOVERY_TRACE_SENSITIVE_ENV_NAMES = frozenset(
    {
        "NODETRUST_RECOVERY_DATABASE_URL",
        "NODETRUST_RECOVERY_ARTIFACT_ROOT",
        "NODETRUST_RESTORE_DATABASE_URL",
        "NODETRUST_RESTORE_ARTIFACT_ROOT",
        "NODETRUST_RECOVERY_GRAPH_URI",
        "NODETRUST_RECOVERY_GRAPH_PASSWORD",
    }
)
EXPLICIT_TRACE_SENSITIVE_ENV_NAMES = (
    frozenset(
        {
            "NODETRUST_SIGNING_KEY_PATH",
        }
    )
    | RECOVERY_TRACE_SENSITIVE_ENV_NAMES
    | DATABASE_PASSWORD_FILE_ENV_NAMES
)
COMPOSE_ENV_REFERENCE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)[^}]*}")
COMPOSE_REQUIRED_ENV_REFERENCE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)(?::)?\?[^}]*}")


class LocalConfigContractTest(unittest.TestCase):
    """Keep the checked-in local template useful without making it dangerous."""

    def _load_env_example(self) -> dict[str, str]:
        self.assertTrue(
            ENV_EXAMPLE.is_file(),
            "CON-006 requires a checked-in .env.example containing key names only",
        )
        values: dict[str, str] = {}
        for line_number, raw_line in enumerate(
            ENV_EXAMPLE.read_text(encoding="utf-8").splitlines(), start=1
        ):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            name, separator, value = line.partition("=")
            self.assertEqual(
                separator,
                "=",
                f".env.example:{line_number} must use NAME=value syntax",
            )
            self.assertTrue(
                name and name.replace("_", "").isalnum() and name.upper() == name,
                f".env.example:{line_number} has an invalid environment key name",
            )
            self.assertNotIn(name, values, f"duplicate environment key: {name}")
            values[name] = value.strip()
        return values

    def _load_capabilities(self) -> Mapping[str, object]:
        self.assertTrue(
            CAPABILITIES_CONFIG.is_file(),
            "CON-006 requires configs/local/capabilities.toml",
        )
        with CAPABILITIES_CONFIG.open("rb") as config_file:
            return cast(dict[str, object], tomllib.load(config_file))

    def _load_compose_environment_names(self) -> tuple[set[str], set[str]]:
        self.assertTrue(
            COMPOSE_CONFIG.is_file(),
            "CON-006 requires Compose-facing environment names to be documented",
        )
        contents = COMPOSE_CONFIG.read_text(encoding="utf-8")
        return (
            set(COMPOSE_ENV_REFERENCE.findall(contents)),
            set(COMPOSE_REQUIRED_ENV_REFERENCE.findall(contents)),
        )

    def _load_resolved_compose_services(
        self, required_names: set[str]
    ) -> tuple[Mapping[str, object], Mapping[str, str]]:
        test_values = {
            name: f"con006-test-only-{index}"
            for index, name in enumerate(
                sorted(required_names | COMPOSE_SECRET_ENV_NAMES), start=1
            )
        }
        test_values["NODETRUST_SIGNING_KEY_PATH"] = "/tmp/con006-signing-key"
        for role, (_value_name, file_name) in DATABASE_ROLE_PASSWORD_BINDINGS.items():
            test_values[file_name] = f"/tmp/con006-{role}-database.password"

        process_environment = os.environ.copy()
        for name in (
            COMPOSE_SECRET_ENV_NAMES
            | DATABASE_PASSWORD_FILE_ENV_NAMES
            | MODEL_SECRET_ENV_NAMES
            | LEGACY_SHARED_MODEL_SECRET_ENV_NAMES
            | RECOVERY_CLI_ENV_NAMES
            | OBSOLETE_CALLER_ATTESTATION_ENV_NAMES
        ):
            process_environment.pop(name, None)
        process_environment.update(test_values)
        completed = subprocess.run(
            [
                "docker",
                "compose",
                "--file",
                str(COMPOSE_CONFIG),
                "config",
                "--format",
                "json",
            ],
            cwd=REPOSITORY_ROOT,
            env=process_environment,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            completed.returncode,
            0,
            "Compose must resolve with isolated, test-only required inputs",
        )
        decoded: object = json.loads(completed.stdout)
        self.assertIsInstance(decoded, dict, "resolved Compose config must be an object")
        config = cast(dict[str, object], decoded)
        return self._table(config, "services", "compose"), test_values

    def _load_unresolved_compose(self) -> Mapping[str, object]:
        completed = subprocess.run(
            [
                "docker",
                "compose",
                "--file",
                str(COMPOSE_CONFIG),
                "config",
                "--no-interpolate",
                "--format",
                "json",
            ],
            cwd=REPOSITORY_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            completed.returncode,
            0,
            "Compose must expose its unresolved operator-input contract",
        )
        decoded: object = json.loads(completed.stdout)
        self.assertIsInstance(decoded, dict, "unresolved Compose config must be an object")
        return cast(dict[str, object], decoded)

    def _is_secret_name(self, name: str) -> bool:
        secret_suffixes = (
            "_API_KEY",
            "_TOKEN",
            "_PASSWORD",
            "_SECRET",
            "_CREDENTIAL",
            "_SALT",
            "_AUTH",
            "_ENCRYPTION_KEY",
        )
        return name.endswith(secret_suffixes)

    def _table(
        self, parent: Mapping[str, object], name: str, context: str = "root"
    ) -> Mapping[str, object]:
        value = parent.get(name)
        self.assertIsInstance(value, dict, f"{context}.{name} must be a TOML table")
        return cast(dict[str, object], value)

    def _string(self, table: Mapping[str, object], name: str, context: str) -> str:
        value = table.get(name)
        self.assertIsInstance(value, str, f"{context}.{name} must be a string")
        result = cast(str, value).strip()
        self.assertTrue(result, f"{context}.{name} must not be empty")
        return result

    def _string_list(self, table: Mapping[str, object], name: str, context: str) -> list[str]:
        value = table.get(name)
        self.assertIsInstance(value, list, f"{context}.{name} must be a list")
        items = cast(list[object], value)
        self.assertTrue(items, f"{context}.{name} must not be empty")
        self.assertTrue(
            all(isinstance(item, str) and item.strip() for item in items),
            f"{context}.{name} must contain non-empty strings",
        )
        return cast(list[str], items)

    def _assert_true(self, table: Mapping[str, object], name: str, context: str) -> None:
        self.assertIs(
            table.get(name),
            True,
            f"{context}.{name} must be explicitly true (fail closed)",
        )

    def _assert_false(self, table: Mapping[str, object], name: str, context: str) -> None:
        self.assertIs(
            table.get(name),
            False,
            f"{context}.{name} must be explicitly false",
        )

    def _assert_positive(self, table: Mapping[str, object], name: str, context: str) -> None:
        value = table.get(name)
        valid_number = isinstance(value, (int, float)) and not isinstance(value, bool)
        self.assertTrue(valid_number, f"{context}.{name} must be numeric")
        numeric_value = cast(int | float, value)
        self.assertGreater(numeric_value, 0, f"{context}.{name} must be positive")

    def test_env_example_declares_empty_operator_inputs_only(self) -> None:
        environment = self._load_env_example()
        operator_inputs = (
            COMPOSE_SECRET_ENV_NAMES
            | COMPOSE_ONLY_REQUIRED_ENV_NAMES
            | RECOVERY_CLI_ENV_NAMES
        )
        missing_operator_inputs = operator_inputs - environment.keys()
        self.assertEqual(
            missing_operator_inputs,
            set(),
            ".env.example must declare every operator-provided local capability",
        )
        declared_legacy_shared_model_keys = (
            LEGACY_SHARED_MODEL_SECRET_ENV_NAMES & environment.keys()
        )
        self.assertEqual(
            declared_legacy_shared_model_keys,
            set(),
            "legacy shared-provider model credentials must not be operator inputs",
        )
        obsolete_operator_inputs = (
            OBSOLETE_CALLER_ATTESTATION_ENV_NAMES & environment.keys()
        )
        self.assertEqual(
            obsolete_operator_inputs,
            set(),
            "caller-attested disk identity, encryption boolean, and encryption secret "
            "must not be operator inputs",
        )

        nonempty_operator_inputs = {
            name for name in operator_inputs if name in environment and environment[name]
        }
        self.assertEqual(
            nonempty_operator_inputs,
            set(),
            "operator-provided Compose inputs must have empty example values",
        )

        secret_names = {name for name in environment if self._is_secret_name(name)}
        self.assertTrue(secret_names, ".env.example must declare its secret key names")
        for name in secret_names:
            allowed_placeholders = {
                "",
                "<redacted>",
                "<set-in-shell>",
                f"${{{name}}}",
            }
            self.assertTrue(
                environment[name] in allowed_placeholders,
                f"{name} must not contain a usable secret value",
            )

    def test_trace_redaction_covers_operator_inputs_and_runtime_aliases(self) -> None:
        environment = self._load_env_example()
        redacted_names = {
            item.strip()
            for item in environment.get("NODETRUST_TRACE_REDACT_KEYS", "").split(",")
            if item.strip()
        }
        declared_secret_names = {name for name in environment if self._is_secret_name(name)}
        required_redaction = (
            COMPOSE_SECRET_ENV_NAMES
            | MODEL_SECRET_ENV_NAMES
            | EXPLICIT_TRACE_SENSITIVE_ENV_NAMES
            | declared_secret_names
        )
        missing_redaction = required_redaction - redacted_names
        self.assertEqual(
            missing_redaction,
            set(),
            "trace redaction must cover operator secrets and container-only aliases",
        )
        unjustified_redaction_names = {
            name
            for name in redacted_names
            if not self._is_secret_name(name)
            and name not in EXPLICIT_TRACE_SENSITIVE_ENV_NAMES
        }
        self.assertEqual(
            unjustified_redaction_names,
            set(),
            "trace redaction may contain only secret names or explicitly sensitive paths, "
            "URLs, roots, and key references",
        )

    def test_compose_inputs_are_declared_as_empty_placeholders(self) -> None:
        environment = self._load_env_example()
        compose_names, compose_required_names = self._load_compose_environment_names()
        compose_secret_names = {name for name in compose_names if self._is_secret_name(name)}
        required_empty_names = (
            compose_required_names
            | compose_secret_names
            | COMPOSE_ONLY_REQUIRED_ENV_NAMES
            | COMPOSE_SECRET_ENV_NAMES
            | RECOVERY_CLI_ENV_NAMES
        )

        self.assertEqual(
            COMPOSE_ONLY_REQUIRED_ENV_NAMES - compose_required_names,
            set(),
            "deployment paths, role-password file paths, and the Projector graph password "
            "must use fail-closed Compose interpolation",
        )
        self.assertEqual(
            COMPOSE_SECRET_ENV_NAMES - compose_required_names,
            set(),
            "Compose must fail closed when an operator-provided deployment secret is missing",
        )
        self.assertEqual(
            RECOVERY_CLI_ENV_NAMES & compose_names,
            set(),
            "host recovery CLI capabilities must not become Compose deployment inputs",
        )
        self.assertEqual(
            OBSOLETE_CALLER_ATTESTATION_ENV_NAMES & compose_names,
            set(),
            "Compose must not consume caller-attested recovery claims",
        )
        self.assertEqual(
            LEGACY_SHARED_MODEL_SECRET_ENV_NAMES & compose_names,
            set(),
            "legacy shared-provider model credentials must not be Compose inputs",
        )
        self.assertEqual(
            required_empty_names - environment.keys(),
            set(),
            ".env.example must declare every required deployment and recovery input",
        )
        nonempty_placeholder_names = {
            name for name in required_empty_names if name in environment and environment[name]
        }
        self.assertEqual(
            nonempty_placeholder_names,
            set(),
            "required and secret Compose inputs must have empty example values",
        )

    def test_database_password_files_are_explicit_distinct_operator_capabilities(self) -> None:
        environment = self._load_env_example()
        compose_names, compose_required_names = self._load_compose_environment_names()
        compose = self._load_unresolved_compose()
        raw_secret_definitions = compose.get("secrets")
        self.assertIsInstance(
            raw_secret_definitions,
            dict,
            "Compose must declare its role-password secret sources",
        )
        secret_definitions = cast(dict[str, object], raw_secret_definitions)
        redacted_names = {
            item.strip()
            for item in environment.get("NODETRUST_TRACE_REDACT_KEYS", "").split(",")
            if item.strip()
        }
        problems: list[str] = []
        for name in sorted(DATABASE_PASSWORD_FILE_ENV_NAMES - compose_required_names):
            problems.append(f"{name} is not a fail-closed Compose input")
        for name in sorted(DATABASE_PASSWORD_FILE_ENV_NAMES - environment.keys()):
            problems.append(f"{name} is absent from .env.example")

        for role, (value_name, file_name) in DATABASE_ROLE_PASSWORD_BINDINGS.items():
            if value_name is None:
                self.assertNotIn("NODETRUST_API_DATABASE_PASSWORD", COMPOSE_SECRET_ENV_NAMES)
                if "NODETRUST_API_DATABASE_PASSWORD" in compose_names:
                    problems.append("NODETRUST_API_DATABASE_PASSWORD is a runtime Compose input")
                if "NODETRUST_API_DATABASE_PASSWORD" in environment:
                    problems.append("NODETRUST_API_DATABASE_PASSWORD is an operator input")
            else:
                self.assertNotEqual(value_name, file_name)
                self.assertIn(value_name, COMPOSE_SECRET_ENV_NAMES)
                if value_name not in compose_names:
                    problems.append(f"{value_name} is absent from the runtime Compose inputs")
                if environment.get(value_name) != "":
                    problems.append(f"{value_name} is not an empty runtime-password input")
            self.assertNotIn(file_name, COMPOSE_SECRET_ENV_NAMES)
            if value_name is not None:
                self.assertTrue(self._is_secret_name(value_name))
            self.assertFalse(
                self._is_secret_name(file_name),
                "operator paths must not broaden the generic secret-value classifier",
            )
            self.assertIn(
                file_name,
                EXPLICIT_TRACE_SENSITIVE_ENV_NAMES,
                "operator secret paths require explicit trace sensitivity",
            )
            if file_name not in compose_names:
                problems.append(f"{file_name} is absent from the operator Compose inputs")
            if environment.get(file_name) != "":
                problems.append(f"{file_name} is not an empty operator file-path input")
            if file_name not in redacted_names:
                problems.append(f"{file_name} is absent from explicit trace redaction")

            secret_name = f"nodetrust_{role}_database_password"
            raw_definition = secret_definitions.get(secret_name)
            if not isinstance(raw_definition, dict):
                problems.append(f"Compose does not declare {secret_name}")
                continue
            definition = cast(dict[str, object], raw_definition)
            if "environment" in definition:
                problems.append(f"{secret_name} is environment-materialized")
            forbidden_source_kinds = set(definition) - {"file", "name"}
            if forbidden_source_kinds:
                problems.append(
                    f"{secret_name} has forbidden source fields {sorted(forbidden_source_kinds)}"
                )
            file_reference = definition.get("file")
            required_reference = re.compile(rf"\$\{{{re.escape(file_name)}:\?[^}}]+\}}$")
            if not isinstance(file_reference, str):
                problems.append(f"{secret_name} does not originate from an operator file")
            elif required_reference.search(file_reference) is None:
                problems.append(f"{secret_name} does not require exactly {file_name}")

        self.assertEqual(
            problems,
            [],
            "database-role passwords require distinct empty operator file paths while "
            "runtime password values remain separate:\n- " + "\n- ".join(problems),
        )

    def test_model_secrets_are_mapped_to_isolated_runtime_aliases(self) -> None:
        _, compose_required_names = self._load_compose_environment_names()
        services, test_values = self._load_resolved_compose_services(compose_required_names)
        sensitive_model_names = (
            MODEL_SECRET_ENV_NAMES | LEGACY_SHARED_MODEL_SECRET_ENV_NAMES
        )
        observed_locations: set[tuple[str, str]] = set()
        service_environments: dict[str, Mapping[str, object]] = {}

        for service_name, raw_service in services.items():
            self.assertIsInstance(service_name, str)
            self.assertIsInstance(raw_service, dict)
            service = cast(dict[str, object], raw_service)
            raw_environment = service.get("environment", {})
            self.assertIsInstance(
                raw_environment,
                dict,
                f"compose.services.{service_name}.environment must be a mapping",
            )
            service_environment = cast(dict[str, object], raw_environment)
            service_environments[service_name] = service_environment
            observed_locations.update(
                (service_name, name)
                for name in sensitive_model_names
                if name in service_environment
            )

        expected_locations = {
            (service_name, model_secret_name)
            for service_name, model_secret_name in MODEL_SECRET_BINDINGS.items()
        }
        self.assertEqual(
            observed_locations,
            expected_locations,
            "model secrets must appear only as runtime aliases on their isolated roles",
        )
        for service_name, model_secret_name in MODEL_SECRET_BINDINGS.items():
            expected_service_environment = service_environments[service_name]
            self.assertTrue(
                expected_service_environment.get(model_secret_name)
                == test_values[model_secret_name],
                f"{service_name} must receive only its role-scoped {model_secret_name}",
            )

    def test_all_local_bindings_are_explicitly_loopback_only(self) -> None:
        config = self._load_capabilities()
        network = self._table(config, "network")
        bindings = self._table(network, "bindings", "network")
        self.assertTrue(bindings, "network.bindings must name every local listener")
        for service, configured_host in bindings.items():
            self.assertIsInstance(
                configured_host,
                str,
                f"network.bindings.{service} must be an IP address",
            )
            host = cast(str, configured_host)
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                self.fail(
                    f"network.bindings.{service} must be an explicit loopback IP, got {host!r}"
                )
            self.assertTrue(
                address.is_loopback,
                f"network.bindings.{service} exposes a non-loopback listener",
            )

    def test_budget_layers_and_semaphores_are_complete_and_positive(self) -> None:
        config = self._load_capabilities()
        budgets = self._table(config, "budgets")
        task = self._table(budgets, "task", "budgets")
        for key in (
            "max_tokens_in",
            "max_tokens_out",
            "max_cost_usd",
            "max_tool_calls",
            "max_wall_seconds",
            "max_fetches_per_source",
        ):
            self._assert_positive(task, key, "budgets.task")
        self.assertEqual(task.get("max_tool_calls"), 40)
        self.assertEqual(task.get("max_wall_seconds"), 300)

        entity_day = self._table(budgets, "entity_day", "budgets")
        self._assert_positive(entity_day, "max_cost_usd", "budgets.entity_day")

        run_day = self._table(budgets, "run_day", "budgets")
        self._assert_positive(run_day, "max_cost_usd", "budgets.run_day")
        self.assertEqual(run_day.get("max_cost_usd"), 2)

        replay = self._table(budgets, "replay_30_day", "budgets")
        self._assert_positive(replay, "max_cost_usd", "budgets.replay_30_day")
        self.assertEqual(replay.get("max_cost_usd"), 60)

        source = self._table(budgets, "source", "budgets")
        self._assert_positive(source, "max_requests_per_second", "budgets.source")
        self._assert_positive(source, "max_requests_per_day", "budgets.source")

        semaphores = self._table(config, "semaphores")
        for key in ("research_tasks", "per_source"):
            self._assert_positive(semaphores, key, "semaphores")

    def test_source_allowlist_explicitly_denies_reference_graphs(self) -> None:
        config = self._load_capabilities()
        sources = self._table(config, "sources")
        approved = self._string_list(sources, "approved_adapters", "sources")
        denied = self._string_list(sources, "denied_adapters", "sources")

        def normalize(value: str) -> str:
            return value.strip().lower().replace("-", "_").replace(" ", "_")

        approved_names = {normalize(value) for value in approved}
        denied_names = {normalize(value) for value in denied}
        forbidden = {"opensanctions", "prelinked_sanctions_graph"}
        self.assertTrue(
            forbidden.issubset(denied_names),
            "OpenSanctions and pre-linked sanctions graphs must be explicitly denied",
        )
        self.assertTrue(
            approved_names.isdisjoint(forbidden),
            "reference-only sanctions datasets must never be approved source adapters",
        )

    def test_artifact_paths_are_immutable_and_content_addressed(self) -> None:
        config = self._load_capabilities()
        artifacts = self._table(config, "artifacts")
        self._assert_true(artifacts, "immutable", "artifacts")
        self._assert_true(artifacts, "content_addressed", "artifacts")
        self.assertEqual(artifacts.get("digest_algorithm"), "sha256")
        path_template = self._string(artifacts, "path_template", "artifacts")
        self.assertIn("{digest}", path_template)
        self.assertNotIn(
            "..",
            PurePosixPath(path_template).parts,
            "artifact path templates must stay beneath their configured root",
        )
        self.assertFalse(
            PurePosixPath(path_template).is_absolute(),
            "artifact path templates must be repository-data-root relative",
        )

    def test_extractor_and_judge_providers_are_independent(self) -> None:
        config = self._load_capabilities()
        models = self._table(config, "models")
        extractor = self._table(models, "extractor", "models")
        judge = self._table(models, "judge", "models")
        extractor_provider = self._string(extractor, "provider", "models.extractor")
        judge_provider = self._string(judge, "provider", "models.judge")
        self.assertNotEqual(
            extractor_provider.casefold(),
            judge_provider.casefold(),
            "judge and extractor must use different providers, not only different models",
        )
        self.assertEqual(
            extractor.get("api_key_env"),
            "NODETRUST_EXTRACTOR_API_KEY",
            "extractor config must reference its container-only secret alias",
        )
        self.assertEqual(
            judge.get("api_key_env"),
            "NODETRUST_JUDGE_API_KEY",
            "judge config must reference its container-only secret alias",
        )

    def test_role_capability_boundaries_are_explicit(self) -> None:
        config = self._load_capabilities()
        capabilities = self._table(config, "capabilities")
        planner = self._table(capabilities, "planner", "capabilities")
        researcher = self._table(capabilities, "researcher", "capabilities")
        extractor = self._table(capabilities, "extractor", "capabilities")
        committer = self._table(capabilities, "committer", "capabilities")

        self.assertEqual(planner.get("database"), "postgres_read_only_rls")
        self.assertEqual(researcher.get("database"), "none")
        self.assertEqual(researcher.get("source_access"), "source_port_only")
        self.assertEqual(extractor.get("database"), "none")
        self.assertEqual(extractor.get("source_access"), "retained_evidence_only")
        self.assertEqual(committer.get("database"), "security_definer_functions_only")
        self.assertEqual(committer.get("source_access"), "none")
        self.assertEqual(committer.get("egress"), "allowlisted_model_endpoints_only")
        self._assert_false(committer, "url_fetch", "capabilities.committer")
        self._assert_false(committer, "search", "capabilities.committer")
        self._string_list(committer, "model_endpoint_allowlist", "capabilities.committer")

    def test_recovery_uses_exact_preconfigured_cli_capabilities(self) -> None:
        config = self._load_capabilities()
        recovery = self._table(config, "recovery")
        for field in (
            "fail_closed",
        ):
            self._assert_true(recovery, field, "recovery")
        self._assert_true(recovery, "cloud_allowed", "recovery")
        for legacy_local_field in (
            "encryption_required",
            "preflight_verify_physical_store_identity",
            "require_distinct_physical_store",
        ):
            self.assertNotIn(legacy_local_field, recovery)
        self.assertNotIn(
            "operator_supplied_identity_required",
            recovery,
            "recovery evidence must come from host observation, never a caller attestation",
        )

        configured_env_names = [
            value
            for field, value in recovery.items()
            if field.endswith("_env") and isinstance(value, str)
        ]
        self.assertEqual(
            len(configured_env_names),
            len(RECOVERY_CLI_ENV_NAMES),
            "recovery must name each accepted CLI capability exactly once",
        )
        self.assertEqual(
            set(configured_env_names),
            set(RECOVERY_CLI_ENV_NAMES),
            "recovery config must use the exact noninteractive OPS-006 environment contract",
        )
        self.assertEqual(
            set(configured_env_names) & OBSOLETE_CALLER_ATTESTATION_ENV_NAMES,
            set(),
            "recovery config must not trust caller-attested disk or encryption claims",
        )

        environment = self._load_env_example()
        compose_names, _ = self._load_compose_environment_names()
        for key in RECOVERY_CLI_ENV_NAMES:
            self.assertNotIn(key, compose_names)
            self.assertIn(key, environment)
            self.assertFalse(
                environment[key],
                f"{key} must have an empty example value",
            )


if __name__ == "__main__":
    unittest.main()
