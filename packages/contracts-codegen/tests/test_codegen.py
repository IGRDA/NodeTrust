"""Executable red contract for ARC-008 schema code generation.

Primary-Spec: ARC-008

The JSON Schemas are the only hand-authored type source. The generator must validate and
resolve them offline, then deterministically produce useful closed Python and TypeScript
boundaries. Generated artifacts are checked byte-for-byte; they are never hand-edited.
"""

from __future__ import annotations

import importlib.util
import json
import keyword
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from threading import Thread
from types import ModuleType
from typing import Any, Callable, ClassVar, ForwardRef, cast, get_args
from urllib.parse import unquote, urldefrag, urljoin, urlparse

import pytest

JsonObject = dict[str, Any]
SchemaRecord = tuple[Path, JsonObject]

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = REPOSITORY_ROOT / "contracts" / "schema"
GENERATOR_PATH = PACKAGE_ROOT / "src" / "nodetrust_contracts_codegen" / "generate.py"
PYTHON_ARTIFACT = PACKAGE_ROOT / "generated" / "python" / "nodetrust_contracts" / "__init__.py"
TYPESCRIPT_ARTIFACT = PACKAGE_ROOT / "generated" / "typescript" / "index.ts"

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
CODEGEN_SURFACE = (GENERATOR_PATH, PYTHON_ARTIFACT, TYPESCRIPT_ARTIFACT)
REFERENCE_KEYWORDS = ("$ref", "$dynamicRef")
CHECK_FAILURE_TERMS = ("drift", "out of date", "regenerate")
GENERATED_HEADER_TERMS = ("generated", "do not edit", "contracts/schema")
TYPESCRIPT_ESCAPE_PATTERNS = {
    "any": r"(?:[:=<|&,]\s*|\bas\s+)any\b|\bany\[\]",
    "unknown": r"(?:[:=<|&,]\s*|\bas\s+)unknown\b|\bunknown\[\]",
    "Record<string, unknown>": r"Record\s*<\s*string\s*,\s*unknown\s*>",
}


def _read_schemas(schema_root: Path = SCHEMA_ROOT) -> tuple[SchemaRecord, ...]:
    records: list[SchemaRecord] = []
    for path in sorted(schema_root.glob("*.schema.json"), key=lambda candidate: candidate.name):
        try:
            parsed: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            pytest.fail(f"{path.name} must be readable JSON: {error}", pytrace=False)
        if not isinstance(parsed, dict):
            pytest.fail(f"{path.name} must contain a JSON object", pytrace=False)
        records.append((path, cast(JsonObject, parsed)))
    assert records, f"ARC-008 found no registered schemas under {schema_root}"
    return tuple(records)


def _iter_references(
    value: object,
    path: tuple[str, ...] = (),
) -> Iterable[tuple[tuple[str, ...], object]]:
    if isinstance(value, dict):
        for raw_key, child in value.items():
            key = str(raw_key)
            child_path = (*path, key)
            if key in REFERENCE_KEYWORDS:
                yield child_path, child
            yield from _iter_references(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _iter_references(child, (*path, str(index)))


def _pointer_target(document: object, fragment: str) -> object:
    decoded = unquote(fragment)
    if not decoded:
        return document
    if not decoded.startswith("/"):
        for candidate in _walk_objects(document):
            if candidate.get("$anchor") == decoded or candidate.get("$dynamicAnchor") == decoded:
                return candidate
        raise KeyError(f"unknown anchor #{decoded}")
    current = document
    for encoded_part in decoded[1:].split("/"):
        part = encoded_part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and part in current:
            current = current[part]
            continue
        if isinstance(current, list) and part.isdecimal() and int(part) < len(current):
            current = current[int(part)]
            continue
        raise KeyError(f"unknown JSON Pointer #{decoded}")
    return current


def _walk_objects(value: object) -> Iterable[JsonObject]:
    if isinstance(value, dict):
        typed = cast(JsonObject, value)
        yield typed
        for child in typed.values():
            yield from _walk_objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_objects(child)


def _offline_registry_errors(records: Sequence[SchemaRecord]) -> tuple[str, ...]:
    errors: list[str] = []
    if not records:
        errors.append("offline schema registry must not be empty")
    registry: dict[str, JsonObject] = {}
    origins: dict[str, str] = {}
    for path, schema in records:
        schema_id = schema.get("$id")
        if not isinstance(schema_id, str) or not schema_id.strip():
            errors.append(f"{path.name}: missing nonblank $id")
            continue
        document_uri, fragment = urldefrag(schema_id)
        parsed_id = urlparse(document_uri)
        if fragment or parsed_id.scheme not in {"https", "http"} or not parsed_id.netloc:
            errors.append(f"{path.name}: $id must be an absolute fragment-free URI")
            continue
        if document_uri in registry:
            errors.append(
                f"{path.name}: duplicate $id {document_uri!r} already owned by "
                f"{origins[document_uri]}"
            )
            continue
        registry[document_uri] = schema
        origins[document_uri] = path.name

    for path, schema in records:
        raw_base = schema.get("$id")
        if not isinstance(raw_base, str) or not raw_base.strip():
            continue
        base_uri, _ = urldefrag(raw_base)
        for reference_path, raw_reference in _iter_references(schema):
            location = "/".join(reference_path)
            if not isinstance(raw_reference, str) or not raw_reference.strip():
                errors.append(f"{path.name}:{location}: reference must be a nonblank string")
                continue
            absolute_reference = urljoin(base_uri, raw_reference)
            document_uri, fragment = urldefrag(absolute_reference)
            target_document = registry.get(document_uri)
            if target_document is None:
                errors.append(
                    f"{path.name}:{location}: unregistered offline reference {absolute_reference!r}"
                )
                continue
            try:
                _pointer_target(target_document, fragment)
            except KeyError as error:
                errors.append(f"{path.name}:{location}: {error.args[0]}")
    return tuple(sorted(errors))


def _public_name_errors(records: Sequence[SchemaRecord]) -> tuple[str, ...]:
    errors: list[str] = []
    names: dict[str, str] = {}
    for path, schema in records:
        title = schema.get("title")
        if not isinstance(title, str) or not title:
            errors.append(f"{path.name}: title must name its public boundary type")
            continue
        if not title.isidentifier() or keyword.iskeyword(title):
            errors.append(f"{path.name}: title {title!r} is not a stable Python/TypeScript name")
            continue
        collision_key = title.casefold()
        if collision_key in names:
            errors.append(
                f"{path.name}: public name {title!r} collides with {names[collision_key]}"
            )
            continue
        names[collision_key] = path.name
    return tuple(sorted(errors))


def _required_public_names(records: Sequence[SchemaRecord]) -> tuple[str, ...]:
    names: list[str] = []
    for path, schema in records:
        title = schema.get("title")
        assert isinstance(title, str) and title, f"{path.name} has no public title"
        names.append(title)
    return tuple(names)


def _require_codegen_surface() -> None:
    missing = [path for path in CODEGEN_SURFACE if not path.is_file()]
    if missing:
        rendered = ", ".join(str(path.relative_to(REPOSITORY_ROOT)) for path in missing)
        pytest.skip(f"ARC-008 generator-dependent cases await T066: {rendered}")


def _artifact_paths(root: Path) -> tuple[Path, Path]:
    return (
        root / "python" / "nodetrust_contracts" / "__init__.py",
        root / "typescript" / "index.ts",
    )


def _run_codegen(
    schema_root: Path,
    python_output: Path,
    typescript_output: Path,
    *,
    cwd: Path,
    check: bool = False,
    hash_seed: str = "0",
) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        str(GENERATOR_PATH),
        "--schema-dir",
        str(schema_root),
        "--python-out",
        str(python_output),
        "--typescript-out",
        str(typescript_output),
    ]
    if check:
        command.append("--check")
    environment = os.environ.copy()
    environment["PYTHONHASHSEED"] = hash_seed
    return subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )


def _generate(
    destination: Path,
    *,
    cwd: Path,
    hash_seed: str,
    schema_root: Path = SCHEMA_ROOT,
) -> tuple[Path, Path]:
    python_output, typescript_output = _artifact_paths(destination)
    result = _run_codegen(
        schema_root,
        python_output,
        typescript_output,
        cwd=cwd,
        hash_seed=hash_seed,
    )
    assert result.returncode == 0, (
        f"ARC-008 generation failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert python_output.is_file(), "generator did not create the requested Python artifact"
    assert typescript_output.is_file(), "generator did not create the requested TypeScript artifact"
    return python_output, typescript_output


def _load_generated_module(path: Path) -> ModuleType:
    module_name = f"_arc_008_generated_{path.stat().st_ino}"
    specification = importlib.util.spec_from_file_location(module_name, path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    sys.modules[module_name] = module
    try:
        specification.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


def _unsafe_annotation_parts(annotation: object, seen: set[int] | None = None) -> set[str]:
    visited = set() if seen is None else seen
    identity = id(annotation)
    if identity in visited:
        return set()
    visited.add(identity)
    if annotation is Any:
        return {"Any"}
    if annotation is object:
        return {"object"}
    if isinstance(annotation, ForwardRef):
        expression = annotation.__forward_arg__
        return {expression} if re.search(r"\b(?:Any|object)\b", expression) else set()
    if isinstance(annotation, str):
        return {annotation} if re.search(r"\b(?:Any|object)\b", annotation) else set()
    errors: set[str] = set()
    for argument in get_args(annotation):
        errors.update(_unsafe_annotation_parts(argument, visited))
    return errors


def _without_typescript_comments(source: str) -> str:
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return "\n".join(
        line for line in without_blocks.splitlines() if not line.lstrip().startswith("//")
    )


def _typescript_escape_hatches(source: str) -> tuple[str, ...]:
    uncommented = _without_typescript_comments(source)
    return tuple(
        label
        for label, pattern in TYPESCRIPT_ESCAPE_PATTERNS.items()
        if re.search(pattern, uncommented)
    )


def _check_draft_2020_12_schema(schema: JsonObject) -> str | None:
    jsonschema = import_module("jsonschema")
    validator = getattr(jsonschema, "Draft202012Validator")
    check_schema = cast(Callable[[object], None], getattr(validator, "check_schema"))
    try:
        check_schema(schema)
    except Exception as error:
        return str(error)
    return None


class _NetworkTrap(BaseHTTPRequestHandler):
    requests: ClassVar[list[str]] = []

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler defines this protocol.
        self.requests.append(self.path)
        payload = json.dumps(
            {
                "$schema": DRAFT_2020_12,
                "$id": "http://network-trap.invalid/remote.schema.json",
                "title": "FetchedOverNetwork",
                "type": "string",
            }
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/schema+json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:
        del format, args


def test_arc_008_codegen_surface_exists_at_t066_owned_paths() -> None:
    missing = [path for path in CODEGEN_SURFACE if not path.is_file()]
    rendered = [str(path.relative_to(REPOSITORY_ROOT)) for path in missing]
    assert not missing, (
        "ARC-008/T066 requires one generator and both committed generated artifacts; "
        f"missing: {rendered!r}"
    )


def test_arc_008_every_schema_is_draft_2020_12_named_and_offline_resolvable() -> None:
    records = _read_schemas()
    validation_errors: list[str] = []
    schema_ids: list[str] = []
    for path, schema in records:
        if schema.get("$schema") != DRAFT_2020_12:
            validation_errors.append(f"{path.name}: must declare Draft 2020-12")
        schema_error = _check_draft_2020_12_schema(schema)
        if schema_error is not None:
            validation_errors.append(f"{path.name}: invalid Draft 2020-12 schema: {schema_error}")
        schema_id = schema.get("$id")
        if isinstance(schema_id, str):
            schema_ids.append(schema_id)
            if not urlparse(schema_id).path.endswith(f"/{path.name}"):
                validation_errors.append(f"{path.name}: $id must end with its stable filename")

    if len(schema_ids) != len(set(schema_ids)):
        validation_errors.append("schema $id values must be globally unique")
    validation_errors.extend(_offline_registry_errors(records))
    validation_errors.extend(_public_name_errors(records))
    assert not validation_errors, "\n".join(sorted(validation_errors))


def test_arc_008_offline_registry_oracle_is_total_and_fail_closed() -> None:
    first: JsonObject = {
        "$schema": DRAFT_2020_12,
        "$id": "https://example.invalid/first.schema.json",
        "title": "First",
        "$defs": {"value": {"type": "string"}},
        "type": "object",
        "properties": {
            "local": {"$ref": "#/$defs/value"},
            "external": {"$ref": "second.schema.json#/$defs/count"},
            "anchored": {"$ref": "second.schema.json#root"},
        },
        "additionalProperties": False,
    }
    second: JsonObject = {
        "$schema": DRAFT_2020_12,
        "$id": "https://example.invalid/second.schema.json",
        "title": "Second",
        "$defs": {"count": {"type": "integer"}},
        "$anchor": "root",
        "type": "integer",
    }
    valid = ((Path("first.schema.json"), first), (Path("second.schema.json"), second))
    assert not _offline_registry_errors(valid)
    assert not _public_name_errors(valid)

    missing_document = json.loads(json.dumps(first))
    cast(JsonObject, missing_document)["properties"] = {
        "value": {"$ref": "https://unregistered.invalid/missing.schema.json"}
    }
    missing_pointer = json.loads(json.dumps(first))
    cast(JsonObject, missing_pointer)["properties"] = {"value": {"$ref": "#/$defs/absent"}}
    wrong_reference = json.loads(json.dumps(first))
    cast(JsonObject, wrong_reference)["properties"] = {"value": {"$ref": 7}}
    duplicate_id = json.loads(json.dumps(first))
    cast(JsonObject, duplicate_id)["title"] = "first"

    assert _offline_registry_errors(())
    assert _offline_registry_errors(
        (
            (
                Path("first.schema.json"),
                {},
            ),
        )
    )
    assert _offline_registry_errors(((Path("first.schema.json"), missing_document),))
    assert _offline_registry_errors(((Path("first.schema.json"), missing_pointer),))
    assert _offline_registry_errors(((Path("first.schema.json"), wrong_reference),))
    assert _public_name_errors(
        (
            (Path("first.schema.json"), first),
            (Path("duplicate.schema.json"), cast(JsonObject, duplicate_id)),
        )
    )


def test_arc_008_public_type_escape_oracles_are_total_and_precise() -> None:
    assert not _unsafe_annotation_parts(list[dict[str, int] | None])
    assert not _unsafe_annotation_parts(ForwardRef("JsonValue"))
    assert _unsafe_annotation_parts(Any) == {"Any"}
    assert _unsafe_annotation_parts(object) == {"object"}
    assert _unsafe_annotation_parts(list[Any]) == {"Any"}
    assert _unsafe_annotation_parts(ForwardRef("dict[str, Any]"))

    recursive_json = """
        // unknown in a comment is harmless.
        export type JsonValue =
          null | boolean | number | string | JsonValue[] |
          { readonly [key: string]: JsonValue };
    """
    assert not _typescript_escape_hatches(recursive_json)
    assert _typescript_escape_hatches("export type Escape = any;") == ("any",)
    assert _typescript_escape_hatches("export type Escape = unknown;") == ("unknown",)
    assert _typescript_escape_hatches("export type Escape = Record<string, unknown>;")


def test_arc_008_generation_is_byte_deterministic_from_arbitrary_working_directories(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    first_cwd = tmp_path / "first-cwd"
    second_cwd = tmp_path / "second-cwd"
    first_cwd.mkdir()
    second_cwd.mkdir()
    first = _generate(tmp_path / "first", cwd=first_cwd, hash_seed="1")
    second = _generate(tmp_path / "second", cwd=second_cwd, hash_seed="8675309")

    for first_path, second_path in zip(first, second, strict=True):
        first_bytes = first_path.read_bytes()
        second_bytes = second_path.read_bytes()
        assert first_bytes == second_bytes
        assert b"\r\n" not in first_bytes
        assert str(REPOSITORY_ROOT).encode() not in first_bytes
        assert str(tmp_path).encode() not in first_bytes


def test_arc_008_python_public_exports_cover_every_schema_without_type_escapes(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    records = _read_schemas()
    python_output, _ = _generate(tmp_path / "generated", cwd=tmp_path, hash_seed="13")
    module = _load_generated_module(python_output)
    try:
        pydantic = import_module("pydantic")
        base_model = cast(type[Any], getattr(pydantic, "BaseModel"))
        raw_exports = getattr(module, "__all__", None)
        assert isinstance(raw_exports, (list, tuple))
        assert all(isinstance(name, str) for name in raw_exports)
        exports = cast(Sequence[str], raw_exports)
        assert len(exports) == len(set(exports)), "Python __all__ contains duplicate names"
        required_names = _required_public_names(records)
        assert set(required_names) <= set(exports)

        generated_models: dict[str, type[Any]] = {
            name: value
            for name, value in vars(module).items()
            if isinstance(value, type)
            and issubclass(value, base_model)
            and value is not base_model
            and value.__module__ == module.__name__
        }
        for name in required_names:
            model = generated_models.get(name)
            assert model is not None, f"schema title {name!r} has no public Pydantic boundary"

        unsafe_fields: list[str] = []
        for model_name, model in generated_models.items():
            for field_name, field in model.model_fields.items():
                unsafe = _unsafe_annotation_parts(field.annotation)
                if unsafe:
                    unsafe_fields.append(f"{model_name}.{field_name}: {sorted(unsafe)!r}")
        assert not unsafe_fields, (
            "generated Python boundaries must use concrete types or recursive JsonValue, "
            "never Any/object:\n" + "\n".join(unsafe_fields)
        )

        for path, schema in records:
            if (
                schema.get("type") == "object"
                and schema.get("additionalProperties") is False
                and not any(keyword_name in schema for keyword_name in ("oneOf", "anyOf"))
            ):
                title = cast(str, schema["title"])
                model = generated_models[title]
                assert model.model_config.get("extra") == "forbid", (
                    f"{path.name} is closed but {title} does not reject extra fields"
                )
    finally:
        sys.modules.pop(module.__name__, None)


def test_arc_008_typescript_public_exports_cover_every_schema_without_type_escapes(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    records = _read_schemas()
    _, typescript_output = _generate(tmp_path / "generated", cwd=tmp_path, hash_seed="21")
    source = typescript_output.read_text(encoding="utf-8")
    uncommented = _without_typescript_comments(source)
    for name in _required_public_names(records):
        declaration = re.compile(rf"\bexport\s+(?:interface|type)\s+{re.escape(name)}\b")
        assert declaration.search(uncommented), f"missing public TypeScript export {name}"

    violations = _typescript_escape_hatches(uncommented)
    assert not violations, (
        "generated TypeScript boundaries must use concrete types or recursive JsonValue; "
        f"found escape hatches: {violations!r}"
    )


def test_arc_008_generated_files_are_marked_and_equal_fresh_output(tmp_path: Path) -> None:
    _require_codegen_surface()
    fresh_python, fresh_typescript = _generate(
        tmp_path / "fresh",
        cwd=tmp_path,
        hash_seed="34",
    )
    for committed, fresh in (
        (PYTHON_ARTIFACT, fresh_python),
        (TYPESCRIPT_ARTIFACT, fresh_typescript),
    ):
        committed_bytes = committed.read_bytes()
        assert committed_bytes == fresh.read_bytes(), (
            f"{committed.relative_to(REPOSITORY_ROOT)} drifted from fresh generation"
        )
        header = committed_bytes[:500].decode("utf-8").casefold()
        for term in GENERATED_HEADER_TERMS:
            assert term in header, f"generated header must include {term!r}"


def test_arc_008_default_check_mode_is_non_mutating_and_passes_from_any_cwd(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    before = (PYTHON_ARTIFACT.read_bytes(), TYPESCRIPT_ARTIFACT.read_bytes())
    result = subprocess.run(
        [sys.executable, str(GENERATOR_PATH), "--check"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONHASHSEED": "55"},
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, (
        "clean committed artifacts must pass `generate.py --check` from any cwd:\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    after = (PYTHON_ARTIFACT.read_bytes(), TYPESCRIPT_ARTIFACT.read_bytes())
    assert after == before, "check mode must never rewrite generated artifacts"


@pytest.mark.parametrize("artifact_index", (0, 1), ids=("python", "typescript"))
def test_arc_008_check_mode_fails_actionably_without_rewriting_drift(
    tmp_path: Path,
    artifact_index: int,
) -> None:
    _require_codegen_surface()
    python_output, typescript_output = _generate(
        tmp_path / "drifted",
        cwd=tmp_path,
        hash_seed="89",
    )
    outputs = (python_output, typescript_output)
    drifted = outputs[artifact_index]
    drifted.write_bytes(drifted.read_bytes() + b"\nHAND_EDIT\n")
    before = tuple(path.read_bytes() for path in outputs)
    result = _run_codegen(
        SCHEMA_ROOT,
        python_output,
        typescript_output,
        cwd=tmp_path,
        check=True,
        hash_seed="144",
    )
    assert result.returncode != 0
    assert tuple(path.read_bytes() for path in outputs) == before, (
        "check mode detected drift but rewrote an artifact"
    )
    diagnostic = f"{result.stdout}\n{result.stderr}".casefold()
    assert drifted.name.casefold() in diagnostic
    assert any(term in diagnostic for term in CHECK_FAILURE_TERMS)


def test_arc_008_check_mode_reports_missing_outputs_without_creating_them(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    python_output, typescript_output = _artifact_paths(tmp_path / "missing")
    result = _run_codegen(
        SCHEMA_ROOT,
        python_output,
        typescript_output,
        cwd=tmp_path,
        check=True,
    )
    assert result.returncode != 0
    assert not python_output.exists()
    assert not typescript_output.exists()
    diagnostic = f"{result.stdout}\n{result.stderr}".casefold()
    assert "missing" in diagnostic
    assert python_output.name.casefold() in diagnostic
    assert typescript_output.name.casefold() in diagnostic


def test_arc_008_generator_rejects_an_invalid_schema_before_writing(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    schema_root = tmp_path / "invalid-schemas"
    schema_root.mkdir()
    invalid_path = schema_root / "broken.schema.json"
    invalid_path.write_text(
        json.dumps(
            {
                "$schema": DRAFT_2020_12,
                "$id": "https://example.invalid/broken.schema.json",
                "title": "Broken",
                "type": 7,
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    python_output, typescript_output = _artifact_paths(tmp_path / "invalid-output")
    result = _run_codegen(
        schema_root,
        python_output,
        typescript_output,
        cwd=tmp_path,
    )
    assert result.returncode != 0
    assert not python_output.exists()
    assert not typescript_output.exists()
    diagnostic = f"{result.stdout}\n{result.stderr}".casefold()
    assert invalid_path.name in diagnostic
    assert "schema" in diagnostic and ("invalid" in diagnostic or "type" in diagnostic)


def test_arc_008_generator_never_fetches_an_unregistered_reference(
    tmp_path: Path,
) -> None:
    _require_codegen_surface()
    _NetworkTrap.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _NetworkTrap)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    server_address = server.server_address
    assert isinstance(server_address, tuple) and len(server_address) >= 2
    host = str(server_address[0])
    port = int(server_address[1])
    remote_reference = f"http://{host}:{port}/remote.schema.json"
    try:
        schema_root = tmp_path / "closed-registry"
        schema_root.mkdir()
        schema_path = schema_root / "network-trap.schema.json"
        schema_path.write_text(
            json.dumps(
                {
                    "$schema": DRAFT_2020_12,
                    "$id": "https://example.invalid/network-trap.schema.json",
                    "title": "NetworkTrap",
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"payload": {"$ref": remote_reference}},
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        python_output, typescript_output = _artifact_paths(tmp_path / "network-output")
        result = _run_codegen(
            schema_root,
            python_output,
            typescript_output,
            cwd=tmp_path,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert result.returncode != 0
    assert not _NetworkTrap.requests, (
        "generator attempted network fallback for an unregistered schema reference"
    )
    assert not python_output.exists()
    assert not typescript_output.exists()
    diagnostic = f"{result.stdout}\n{result.stderr}".casefold()
    assert remote_reference.casefold() in diagnostic
    assert "unregistered" in diagnostic or "offline" in diagnostic
