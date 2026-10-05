"""Generate deterministic Python and TypeScript boundaries from JSON Schema."""

from __future__ import annotations

import argparse
import importlib
import json
import keyword
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast
from urllib.parse import unquote, urldefrag, urljoin, urlparse

DRAFT_2020_12 = "https://json-schema.org/draft/2020-12/schema"
REFERENCE_KEYWORDS = frozenset({"$ref", "$dynamicRef"})
SCHEMA_MAP_KEYWORDS = frozenset(
    {"$defs", "definitions", "dependentSchemas", "patternProperties", "properties"}
)
SCHEMA_VALUE_KEYWORDS = frozenset(
    {
        "additionalProperties",
        "items",
        "unevaluatedProperties",
    }
)
SCHEMA_LIST_KEYWORDS = frozenset({"prefixItems"})

Schema = dict[str, object]


class CodegenError(Exception):
    """A deterministic, actionable generation failure."""


class _ValidatorClass(Protocol):
    def check_schema(self, schema: object) -> None: ...


@dataclass(frozen=True)
class SchemaDocument:
    path: Path
    schema: Schema
    uri: str
    title: str


@dataclass(frozen=True)
class ModelNode:
    name: str
    document: SchemaDocument
    schema: Schema
    public_root: bool


def _walk_objects(value: object) -> Iterable[Schema]:
    if isinstance(value, dict):
        schema = cast(Schema, value)
        yield schema
        for key in sorted(schema):
            yield from _walk_objects(schema[key])
    elif isinstance(value, list):
        for child in value:
            yield from _walk_objects(child)


def _iter_references(value: object) -> Iterable[tuple[str, object]]:
    if isinstance(value, dict):
        schema = cast(Schema, value)
        for key in sorted(schema):
            child = schema[key]
            if key in REFERENCE_KEYWORDS:
                yield key, child
            for nested_key, reference in _iter_references(child):
                yield f"{key}/{nested_key}", reference
    elif isinstance(value, list):
        for index, child in enumerate(value):
            for nested_key, reference in _iter_references(child):
                yield f"{index}/{nested_key}", reference


def _pointer_target(document: object, fragment: str) -> object:
    decoded = unquote(fragment)
    if not decoded:
        return document
    if not decoded.startswith("/"):
        for candidate in _walk_objects(document):
            if candidate.get("$anchor") == decoded or candidate.get("$dynamicAnchor") == decoded:
                return candidate
        raise CodegenError(f"unknown schema anchor #{decoded}")

    current = document
    for encoded_part in decoded[1:].split("/"):
        part = encoded_part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdecimal() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise CodegenError(f"unknown JSON Pointer #{decoded}")
    return current


class OfflineRegistry:
    """A closed registry that never falls back to a network resolver."""

    def __init__(self, documents: Sequence[SchemaDocument]) -> None:
        self._documents = {document.uri: document for document in documents}
        self._owners: dict[int, SchemaDocument] = {}
        for document in documents:
            for node in _walk_objects(document.schema):
                self._owners[id(node)] = document

    def resolve(self, document: SchemaDocument, reference: str) -> tuple[SchemaDocument, object]:
        absolute = urljoin(document.uri, reference)
        document_uri, fragment = urldefrag(absolute)
        target_document = self._documents.get(document_uri)
        if target_document is None:
            raise CodegenError(
                f"unregistered offline reference {absolute!r}; network resolution is disabled"
            )
        target = _pointer_target(target_document.schema, fragment)
        return target_document, target

    def owner(self, node: Schema) -> SchemaDocument:
        return self._owners[id(node)]


def _draft_validator() -> _ValidatorClass:
    try:
        module = importlib.import_module("jsonschema")
    except ModuleNotFoundError as error:
        raise CodegenError("jsonschema is required to validate Draft 2020-12 contracts") from error
    return cast(_ValidatorClass, getattr(module, "Draft202012Validator"))


def _load_documents(schema_directory: Path) -> tuple[SchemaDocument, ...]:
    try:
        paths = sorted(schema_directory.glob("*.schema.json"), key=lambda path: path.name)
    except OSError as error:
        raise CodegenError(f"cannot list schema directory {schema_directory}: {error}") from error
    if not paths:
        raise CodegenError(f"schema directory contains no *.schema.json files: {schema_directory}")

    validator = _draft_validator()
    documents: list[SchemaDocument] = []
    seen_uris: dict[str, str] = {}
    seen_titles: dict[str, str] = {}

    for path in paths:
        try:
            decoded: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise CodegenError(f"{path.name}: invalid JSON schema: {error}") from error
        if not isinstance(decoded, dict):
            raise CodegenError(f"{path.name}: schema root must be an object")
        schema = cast(Schema, decoded)

        if schema.get("$schema") != DRAFT_2020_12:
            raise CodegenError(f"{path.name}: schema must declare Draft 2020-12")
        try:
            validator.check_schema(schema)
        except Exception as error:
            raise CodegenError(f"{path.name}: invalid Draft 2020-12 schema: {error}") from error

        raw_uri = schema.get("$id")
        if not isinstance(raw_uri, str) or not raw_uri.strip():
            raise CodegenError(f"{path.name}: schema requires a nonblank $id")
        uri, fragment = urldefrag(raw_uri)
        parsed_uri = urlparse(uri)
        if fragment or parsed_uri.scheme not in {"http", "https"} or not parsed_uri.netloc:
            raise CodegenError(f"{path.name}: $id must be an absolute fragment-free URI")
        previous_uri = seen_uris.get(uri)
        if previous_uri is not None:
            raise CodegenError(f"{path.name}: duplicate $id {uri!r} already used by {previous_uri}")

        raw_title = schema.get("title")
        if not isinstance(raw_title, str) or not raw_title:
            raise CodegenError(f"{path.name}: schema requires a public title")
        if not raw_title.isidentifier() or keyword.iskeyword(raw_title):
            raise CodegenError(
                f"{path.name}: title {raw_title!r} is not a stable Python/TypeScript name"
            )
        title_key = raw_title.casefold()
        previous_title = seen_titles.get(title_key)
        if previous_title is not None:
            raise CodegenError(
                f"{path.name}: public title {raw_title!r} collides with {previous_title}"
            )

        seen_uris[uri] = path.name
        seen_titles[title_key] = path.name
        documents.append(SchemaDocument(path=path, schema=schema, uri=uri, title=raw_title))

    registry = OfflineRegistry(documents)
    for document in documents:
        for location, raw_reference in _iter_references(document.schema):
            if not isinstance(raw_reference, str) or not raw_reference.strip():
                raise CodegenError(
                    f"{document.path.name}:{location}: reference must be a nonblank string"
                )
            try:
                registry.resolve(document, raw_reference)
            except CodegenError as error:
                raise CodegenError(f"{document.path.name}:{location}: {error}") from error
    return tuple(documents)


def _pascal_case(value: str) -> str:
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", value) if part]
    result = "".join(part[:1].upper() + part[1:] for part in parts) or "Value"
    if result[0].isdigit():
        result = f"Value{result}"
    return result


def _is_object_schema(schema: Schema) -> bool:
    raw_type = schema.get("type")
    return (
        raw_type == "object"
        or (isinstance(raw_type, list) and "object" in raw_type)
        or isinstance(schema.get("properties"), dict)
    )


def _deduplicated(expressions: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for expression in expressions:
        if expression not in seen:
            seen.add(expression)
            result.append(expression)
    return result


class TypeRenderer:
    """Render one validated schema registry into both public type systems."""

    def __init__(self, documents: Sequence[SchemaDocument]) -> None:
        self._documents = tuple(documents)
        self._registry = OfflineRegistry(documents)
        self._names: dict[int, str] = {}
        self._nodes: dict[int, ModelNode] = {}
        self._used_names: set[str] = set()

        for document in self._documents:
            self._register(document.title, document, document.schema, public_root=True)
        for document in self._documents:
            self._discover(document.schema, document, document.title, (), root=True)

    def _register(
        self,
        preferred_name: str,
        document: SchemaDocument,
        schema: Schema,
        *,
        public_root: bool,
    ) -> str:
        existing = self._names.get(id(schema))
        if existing is not None:
            return existing
        name = preferred_name
        suffix = 2
        while name.casefold() in self._used_names:
            name = f"{preferred_name}{suffix}"
            suffix += 1
        self._used_names.add(name.casefold())
        self._names[id(schema)] = name
        self._nodes[id(schema)] = ModelNode(name, document, schema, public_root)
        return name

    def _discover(
        self,
        value: object,
        document: SchemaDocument,
        root_title: str,
        name_parts: tuple[str, ...],
        *,
        root: bool = False,
    ) -> None:
        if not isinstance(value, dict):
            return
        schema = cast(Schema, value)
        if not root and _is_object_schema(schema):
            suffix = "".join(_pascal_case(part) for part in name_parts) or "Value"
            self._register(f"{root_title}{suffix}", document, schema, public_root=False)

        for keyword_name in sorted(SCHEMA_MAP_KEYWORDS):
            children = schema.get(keyword_name)
            if not isinstance(children, dict):
                continue
            child_map = cast(dict[str, object], children)
            for child_name in sorted(child_map):
                self._discover(
                    child_map[child_name],
                    document,
                    root_title,
                    (*name_parts, child_name),
                )
        for keyword_name in sorted(SCHEMA_VALUE_KEYWORDS):
            child = schema.get(keyword_name)
            if isinstance(child, dict):
                self._discover(child, document, root_title, (*name_parts, keyword_name))
        for keyword_name in sorted(SCHEMA_LIST_KEYWORDS):
            children = schema.get(keyword_name)
            if not isinstance(children, list):
                continue
            for index, child in enumerate(children, start=1):
                self._discover(
                    child,
                    document,
                    root_title,
                    (*name_parts, f"{keyword_name}{index}"),
                )
        if schema.get("type") is None and not isinstance(schema.get("properties"), dict):
            for union_keyword in ("oneOf", "anyOf"):
                children = schema.get(union_keyword)
                if not isinstance(children, list):
                    continue
                for index, child in enumerate(children, start=1):
                    self._discover(
                        child,
                        document,
                        root_title,
                        (*name_parts, f"{union_keyword}{index}"),
                    )

    def _referenced_type(self, document: SchemaDocument, reference: str, language: str) -> str:
        target_document, target = self._registry.resolve(document, reference)
        if isinstance(target, dict):
            target_schema = cast(Schema, target)
            name = self._names.get(id(target_schema))
            if name is not None:
                return name
            if language == "python":
                return self._python_type(target_schema, target_document)
            return self._typescript_type(target_schema, target_document)
        return "JsonValue"

    def _python_literal(self, value: object) -> str:
        if value is None:
            return "None"
        if isinstance(value, (str, bool, int)) and not isinstance(value, float):
            return f"Literal[{value!r}]"
        return "JsonValue"

    def _typescript_literal(self, value: object) -> str:
        if value is None or isinstance(value, (str, bool, int, float)):
            return json.dumps(value, ensure_ascii=True, separators=(",", ":"))
        return "JsonValue"

    def _python_kind(self, kind: str, schema: Schema, document: SchemaDocument) -> str:
        if kind == "null":
            return "None"
        if kind == "boolean":
            return "bool"
        if kind == "integer":
            return "int"
        if kind == "number":
            return "int | float"
        if kind == "string":
            string_format = schema.get("format")
            if string_format == "date-time":
                return "datetime"
            if string_format == "date":
                return "date"
            if string_format == "uuid":
                return "UUID"
            return "str"
        if kind == "array":
            prefix_items = schema.get("prefixItems")
            if isinstance(prefix_items, list) and prefix_items:
                parts = [self._python_type(item, document) for item in prefix_items]
                return f"tuple[{', '.join(parts)}]"
            items = schema.get("items", {})
            if items is False:
                return "list[Never]"
            return f"list[{self._python_type(items, document)}]"
        if kind == "object":
            name = self._names.get(id(schema))
            if name is not None:
                return name
            additional = schema.get("additionalProperties", {})
            if additional is False:
                return "dict[str, Never]"
            return f"dict[str, {self._python_type(additional, document)}]"
        return "JsonValue"

    def _typescript_kind(self, kind: str, schema: Schema, document: SchemaDocument) -> str:
        if kind == "null":
            return "null"
        if kind == "boolean":
            return "boolean"
        if kind in {"integer", "number"}:
            return "number"
        if kind == "string":
            return "string"
        if kind == "array":
            prefix_items = schema.get("prefixItems")
            if isinstance(prefix_items, list) and prefix_items:
                parts = [self._typescript_type(item, document) for item in prefix_items]
                return f"readonly [{', '.join(parts)}]"
            items = schema.get("items", {})
            if items is False:
                return "ReadonlyArray<never>"
            return f"ReadonlyArray<{self._typescript_type(items, document)}>"
        if kind == "object":
            name = self._names.get(id(schema))
            if name is not None:
                return name
            additional = schema.get("additionalProperties", {})
            if additional is False:
                return "{ readonly [key: string]: never }"
            return (
                "{ readonly [key: string]: "
                f"{self._typescript_type(additional, document)} }}"
            )
        return "JsonValue"

    def _python_type(self, value: object, document: SchemaDocument) -> str:
        if value is True:
            return "JsonValue"
        if value is False:
            return "Never"
        if not isinstance(value, dict):
            return "JsonValue"
        schema = cast(Schema, value)

        for reference_keyword in ("$ref", "$dynamicRef"):
            reference = schema.get(reference_keyword)
            if isinstance(reference, str):
                return self._referenced_type(document, reference, "python")
        if "const" in schema:
            return self._python_literal(schema["const"])
        raw_enum = schema.get("enum")
        if isinstance(raw_enum, list) and raw_enum:
            literals = [self._python_literal(item) for item in raw_enum]
            if "JsonValue" not in literals:
                values = [literal.removeprefix("Literal[").removesuffix("]") for literal in literals]
                return f"Literal[{', '.join(values)}]"

        raw_type = schema.get("type")
        if isinstance(raw_type, list):
            return " | ".join(
                _deduplicated(
                    self._python_kind(kind, schema, document)
                    for kind in raw_type
                    if isinstance(kind, str)
                )
            ) or "JsonValue"
        if isinstance(raw_type, str):
            return self._python_kind(raw_type, schema, document)
        if isinstance(schema.get("properties"), dict):
            return self._python_kind("object", schema, document)
        for union_keyword in ("oneOf", "anyOf"):
            alternatives = schema.get(union_keyword)
            if isinstance(alternatives, list) and alternatives:
                return " | ".join(
                    _deduplicated(self._python_type(item, document) for item in alternatives)
                )
        all_of = schema.get("allOf")
        if isinstance(all_of, list) and all_of:
            constrained = [
                expression
                for expression in _deduplicated(
                    self._python_type(item, document) for item in all_of
                )
                if expression != "JsonValue"
            ]
            if constrained:
                return constrained[0]
        return "JsonValue"

    def _typescript_type(self, value: object, document: SchemaDocument) -> str:
        if value is True:
            return "JsonValue"
        if value is False:
            return "never"
        if not isinstance(value, dict):
            return "JsonValue"
        schema = cast(Schema, value)

        for reference_keyword in ("$ref", "$dynamicRef"):
            reference = schema.get(reference_keyword)
            if isinstance(reference, str):
                return self._referenced_type(document, reference, "typescript")
        if "const" in schema:
            return self._typescript_literal(schema["const"])
        raw_enum = schema.get("enum")
        if isinstance(raw_enum, list) and raw_enum:
            return " | ".join(
                _deduplicated(self._typescript_literal(item) for item in raw_enum)
            )

        raw_type = schema.get("type")
        if isinstance(raw_type, list):
            return " | ".join(
                _deduplicated(
                    self._typescript_kind(kind, schema, document)
                    for kind in raw_type
                    if isinstance(kind, str)
                )
            ) or "JsonValue"
        if isinstance(raw_type, str):
            return self._typescript_kind(raw_type, schema, document)
        if isinstance(schema.get("properties"), dict):
            return self._typescript_kind("object", schema, document)
        for union_keyword in ("oneOf", "anyOf"):
            alternatives = schema.get(union_keyword)
            if isinstance(alternatives, list) and alternatives:
                return " | ".join(
                    _deduplicated(self._typescript_type(item, document) for item in alternatives)
                )
        all_of = schema.get("allOf")
        if isinstance(all_of, list) and all_of:
            constrained = [
                expression
                for expression in _deduplicated(
                    self._typescript_type(item, document) for item in all_of
                )
                if expression != "JsonValue"
            ]
            if constrained:
                return constrained[0]
        return "JsonValue"

    def _field_arguments(self, schema: Schema, *, alias: str | None) -> list[str]:
        arguments: list[str] = []
        if alias is not None:
            arguments.append(f"alias={alias!r}")
        raw_type = schema.get("type")
        if isinstance(raw_type, list):
            schema_types = {value for value in raw_type if isinstance(value, str)}
        elif isinstance(raw_type, str):
            schema_types = {raw_type}
        else:
            schema_types = set()
        mappings: tuple[tuple[str, str], ...] = ()
        if "string" in schema_types and schema.get("format") not in {"date", "date-time", "uuid"}:
            mappings = (("minLength", "min_length"), ("maxLength", "max_length"))
        elif "array" in schema_types:
            mappings = (("minItems", "min_length"), ("maxItems", "max_length"))
        elif schema_types & {"integer", "number"}:
            mappings = (
                ("minimum", "ge"),
                ("exclusiveMinimum", "gt"),
                ("maximum", "le"),
                ("exclusiveMaximum", "lt"),
                ("multipleOf", "multiple_of"),
            )
        for schema_name, field_name in mappings:
            value = schema.get(schema_name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                arguments.append(f"{field_name}={value!r}")
        pattern = schema.get("pattern")
        if (
            isinstance(pattern, str)
            and "string" in schema_types
            and schema.get("format") not in {"date", "date-time", "uuid"}
        ):
            arguments.append(f"pattern={pattern!r}")
        return arguments

    def _property_name(self, raw_name: str, used: set[str]) -> tuple[str, str | None]:
        candidate = re.sub(r"\W", "_", raw_name)
        if not candidate or candidate[0].isdigit():
            candidate = f"field_{candidate}"
        if candidate.startswith("_"):
            candidate = f"field{candidate}"
        if keyword.iskeyword(candidate) or candidate in {
            "model_config",
            "model_fields",
            "schema",
        }:
            candidate = f"{candidate}_"
        base = candidate
        suffix = 2
        while candidate in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate)
        return candidate, raw_name if candidate != raw_name else None

    def _python_model(self, node: ModelNode) -> list[str]:
        schema = node.schema
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        property_map = cast(dict[str, object], properties)
        required_raw = schema.get("required")
        required = {
            item for item in required_raw if isinstance(item, str)
        } if isinstance(required_raw, list) else set()
        closed = schema.get("additionalProperties") is False

        lines = [f"class {node.name}(BaseModel):"]
        extra_mode = "forbid" if closed else "allow"
        lines.append(
            f'    model_config = ConfigDict(extra="{extra_mode}", '
            'populate_by_name=True, regex_engine="python-re")'
        )
        if not closed:
            additional = schema.get("additionalProperties", {})
            extra_type = self._python_type(additional, node.document)
            lines.append(
                f"    __pydantic_extra__: dict[str, {extra_type}] = Field(init=False)"
            )

        used_names: set[str] = set()
        for raw_name in sorted(property_map):
            raw_property = property_map[raw_name]
            property_schema = cast(Schema, raw_property) if isinstance(raw_property, dict) else {}
            field_name, alias = self._property_name(raw_name, used_names)
            annotation = self._python_type(raw_property, node.document)
            is_required = raw_name in required
            arguments = self._field_arguments(property_schema, alias=alias)
            if not is_required:
                if "None" not in annotation.split(" | "):
                    annotation = f"{annotation} | None"
                arguments.insert(0, "default=None")
            if arguments:
                lines.append(f"    {field_name}: {annotation} = Field({', '.join(arguments)})")
            else:
                lines.append(f"    {field_name}: {annotation}")
        raw_accessors = schema.get("x-nodetrust-enum-accessors")
        if isinstance(raw_accessors, dict):
            for method_name in sorted(raw_accessors):
                values = raw_accessors[method_name]
                if (
                    not isinstance(method_name, str)
                    or not method_name.isidentifier()
                    or not isinstance(values, list)
                    or not values
                    or not all(isinstance(value, str) for value in values)
                ):
                    continue
                rendered = ", ".join(repr(value) for value in values)
                if len(values) == 1:
                    rendered += ","
                lines.extend(
                    [
                        "",
                        "    @classmethod",
                        f"    def {method_name}(cls) -> tuple[str, ...]:",
                        f"        return ({rendered})",
                    ]
                )
        lines.append("")
        return lines

    def _typescript_model(self, node: ModelNode) -> list[str]:
        schema = node.schema
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        property_map = cast(dict[str, object], properties)
        required_raw = schema.get("required")
        required = {
            item for item in required_raw if isinstance(item, str)
        } if isinstance(required_raw, list) else set()

        lines = [f"export interface {node.name} {{"]
        for raw_name in sorted(property_map):
            rendered_name = raw_name if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", raw_name) else json.dumps(raw_name)
            optional = "" if raw_name in required else "?"
            annotation = self._typescript_type(property_map[raw_name], node.document)
            lines.append(f"  readonly {rendered_name}{optional}: {annotation};")
        if schema.get("additionalProperties") is not False:
            additional = schema.get("additionalProperties", {})
            extra_type = self._typescript_type(additional, node.document)
            lines.append(f"  readonly [key: string]: {extra_type};")
        lines.append("}")
        lines.append("")
        return lines

    def render_python(self) -> bytes:
        nodes = sorted(
            self._nodes.values(),
            key=lambda node: (not _is_object_schema(node.schema), node.name.casefold()),
        )
        body: list[str] = []
        for node in nodes:
            if _is_object_schema(node.schema):
                body.extend(self._python_model(node))
            else:
                annotation = self._python_type_without_self(node)
                body.extend(
                    [
                        f"class {node.name}(RootModel[{annotation}]):",
                        "    pass",
                        "",
                    ]
                )

        for node in nodes:
            body.append(f"{node.name}.model_rebuild()")
        body.append("")
        public_names = sorted(document.title for document in self._documents)
        body.append("__all__ = (")
        for name in public_names:
            body.append(f"    {name!r},")
        body.append(")")
        body.append("")

        rendered_body = "\n".join(body)
        datetime_imports = [
            name for name in ("date", "datetime") if re.search(rf"\b{name}\b", rendered_body)
        ]
        typing_imports = [
            name for name in ("Literal", "Never") if re.search(rf"\b{name}\b", rendered_body)
        ]
        pydantic_imports = [
            name
            for name in ("BaseModel", "ConfigDict", "Field", "JsonValue", "RootModel")
            if re.search(rf"\b{name}\b", rendered_body)
        ]
        lines = [
            '"""Generated from contracts/schema. Do not edit by hand."""',
            "",
            "from __future__ import annotations",
            "",
        ]
        if datetime_imports:
            lines.append(f"from datetime import {', '.join(datetime_imports)}")
        if typing_imports:
            lines.append(f"from typing import {', '.join(typing_imports)}")
        if re.search(r"\bUUID\b", rendered_body):
            lines.append("from uuid import UUID")
        if datetime_imports or typing_imports or re.search(r"\bUUID\b", rendered_body):
            lines.append("")
        lines.append(f"from pydantic import {', '.join(pydantic_imports)}")
        lines.extend(["", ""])
        lines.extend(body)
        return "\n".join(lines).encode("utf-8")

    def _python_type_without_self(self, node: ModelNode) -> str:
        self_name = self._names.pop(id(node.schema))
        try:
            return self._python_type(node.schema, node.document)
        finally:
            self._names[id(node.schema)] = self_name

    def _typescript_type_without_self(self, node: ModelNode) -> str:
        self_name = self._names.pop(id(node.schema))
        try:
            return self._typescript_type(node.schema, node.document)
        finally:
            self._names[id(node.schema)] = self_name

    def render_typescript(self) -> bytes:
        lines = [
            "// Generated from contracts/schema. Do not edit by hand.",
            "",
            "export type JsonValue =",
            "  | null",
            "  | boolean",
            "  | number",
            "  | string",
            "  | ReadonlyArray<JsonValue>",
            "  | { readonly [key: string]: JsonValue };",
            "",
        ]
        nodes = sorted(self._nodes.values(), key=lambda node: node.name.casefold())
        for node in nodes:
            if _is_object_schema(node.schema):
                lines.extend(self._typescript_model(node))
            else:
                annotation = self._typescript_type_without_self(node)
                lines.extend([f"export type {node.name} = {annotation};", ""])
        return "\n".join(lines).encode("utf-8")


def _default_paths() -> tuple[Path, Path, Path]:
    package_root = Path(__file__).resolve().parents[2]
    repository_root = package_root.parents[1]
    return (
        repository_root / "contracts" / "schema",
        package_root / "generated" / "python" / "nodetrust_contracts" / "__init__.py",
        package_root / "generated" / "typescript" / "index.ts",
    )


def _write_outputs(outputs: Sequence[tuple[Path, bytes]]) -> None:
    for output_path, content in outputs:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(content)


def _check_outputs(outputs: Sequence[tuple[Path, bytes]]) -> tuple[str, ...]:
    errors: list[str] = []
    for output_path, expected in outputs:
        if not output_path.is_file():
            errors.append(f"missing generated artifact {output_path.name}; regenerate outputs")
            continue
        try:
            actual = output_path.read_bytes()
        except OSError as error:
            errors.append(f"cannot check generated artifact {output_path.name}: {error}")
            continue
        if actual != expected:
            errors.append(
                f"generated artifact {output_path.name} is out of date (drift); regenerate outputs"
            )
    return tuple(errors)


def _parse_options(argv: Sequence[str] | None) -> tuple[Path, Path, Path, bool]:
    schema_default, python_default, typescript_default = _default_paths()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema-dir", type=Path, default=schema_default)
    parser.add_argument("--python-out", type=Path, default=python_default)
    parser.add_argument("--typescript-out", type=Path, default=typescript_default)
    parser.add_argument(
        "--check",
        action="store_true",
        help="report generated-file drift without changing either output",
    )
    namespace = parser.parse_args(argv)
    return (
        cast(Path, namespace.schema_dir),
        cast(Path, namespace.python_out),
        cast(Path, namespace.typescript_out),
        cast(bool, namespace.check),
    )


def main(argv: Sequence[str] | None = None) -> int:
    schema_directory, python_output, typescript_output, check = _parse_options(argv)
    try:
        documents = _load_documents(schema_directory)
        renderer = TypeRenderer(documents)
        outputs = (
            (python_output, renderer.render_python()),
            (typescript_output, renderer.render_typescript()),
        )
        if check:
            drift = _check_outputs(outputs)
            if drift:
                for diagnostic in drift:
                    print(diagnostic, file=sys.stderr)
                return 1
            return 0
        _write_outputs(outputs)
    except CodegenError as error:
        print(f"code generation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
