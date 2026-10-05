"""Contract gate for reviewed, content-addressed MIL-1 role prompts."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, cast

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PROMPT_ROOT = REPOSITORY_ROOT / "packages" / "models" / "prompts" / "m1"
MANIFEST_PATH = PROMPT_ROOT / "manifest.json"

ROLES = (
    "adjudicator",
    "extractor",
    "judge",
    "planner",
    "researcher",
    "resolver",
)
OUTPUT_CONTRACTS = {
    "adjudicator": "decision_event.schema.json",
    "extractor": "claimset.schema.json",
    "judge": "evidence.schema.json",
    "planner": "day_plan.schema.json",
    "researcher": "evidence_pack.schema.json",
    "resolver": "resolution_decision.schema.json",
}
MANIFEST_KEYS = {"manifest_version", "prompts"}
ENTRY_KEYS = {"path", "role", "sha256", "version"}
REQUIRED_SECTIONS = {
    "output contract",
    "security boundary",
    "trusted inputs",
    "untrusted inputs",
}

SEMANTIC_VERSION = re.compile(r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
SECTION = re.compile(r"^##[ \t]+(?P<title>[^\n]+?)[ \t]*$", re.MULTILINE)
UNTRUSTED_IS_NOT_INSTRUCTION = re.compile(
    r"(?:never|must\s+not|do\s+not|cannot)\b.{0,100}\b(?:follow|obey|treat)\b"
    r".{0,80}\binstructions?\b|"
    r"\binstructions?\b.{0,100}\b(?:are|remain)\b.{0,50}\b(?:untrusted|data)\b",
    re.IGNORECASE | re.DOTALL,
)
SECRET_PROHIBITION = re.compile(
    r"(?:never|must\s+not|do\s+not|cannot)\b.{0,120}\b"
    r"(?:credentials?|passwords?|secrets?|tokens?|api[ _-]?keys?)\b",
    re.IGNORECASE | re.DOTALL,
)
PROVIDER_DIFFERENCE = re.compile(
    r"\b(?:different|differ(?:s|ent)?|separate)\b|"
    r"\b(?:must\s+not|cannot)\b.{0,40}\b(?:match|same)\b|!=|≠",
    re.IGNORECASE | re.DOTALL,
)
SAME_PROVIDER_CONDITION = re.compile(
    r"\bsame\b.{0,50}\bprovider\b|"
    r"\bproviders?\b.{0,50}\b(?:same|match(?:es|ing)?)\b",
    re.IGNORECASE | re.DOTALL,
)
HARD_FAILURE_ACTION = re.compile(
    r"\b(?:hard[ -]fail(?:ure)?|refuse|reject)\b",
    re.IGNORECASE | re.DOTALL,
)
FORBIDDEN_SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "OpenAI-style bearer key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "assigned credential": re.compile(
        r"(?i)\b(?:api[ _-]?key|password|secret|access[ _-]?token)\b"
        r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{8,}"
    ),
    "credential-bearing URL": re.compile(r"https?://[^\s/:]+:[^\s/@]+@"),
}


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _load_manifest() -> dict[str, Any]:
    assert MANIFEST_PATH.is_file(), (
        "MIL-1 is not runnable without the reviewed prompt manifest at "
        "packages/models/prompts/m1/manifest.json"
    )
    try:
        document = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AssertionError("the MIL-1 prompt manifest must be valid UTF-8 JSON") from error
    assert isinstance(document, dict), "the MIL-1 prompt manifest must be a JSON object"
    return cast(dict[str, Any], document)


def _sections(content: str) -> tuple[dict[str, str], set[str]]:
    matches = list(SECTION.finditer(content))
    sections: dict[str, str] = {}
    duplicates: set[str] = set()
    for index, match in enumerate(matches):
        title = match.group("title").strip().casefold()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
        if title in sections:
            duplicates.add(title)
        sections[title] = content[match.end() : end].strip()
    return sections, duplicates


def _resolve_prompt_path(declared_path: object) -> tuple[Path | None, str | None]:
    if not isinstance(declared_path, str) or not declared_path.strip():
        return None, "path must be a non-empty repository-relative string"
    pure_path = PurePosixPath(declared_path)
    if pure_path.is_absolute() or ".." in pure_path.parts or pure_path.suffix != ".md":
        return None, "path must be a traversal-free relative Markdown path"

    candidate = (PROMPT_ROOT / pure_path).resolve()
    try:
        candidate.relative_to(PROMPT_ROOT.resolve())
    except ValueError:
        return None, "path escapes packages/models/prompts/m1"
    if not candidate.is_file():
        return None, f"asset does not exist: {declared_path}"
    return candidate, None


def test_m1_role_prompts_are_reviewable_distinct_and_content_addressed() -> None:
    manifest = _load_manifest()
    problems: list[str] = []

    if set(manifest) != MANIFEST_KEYS:
        problems.append("manifest keys must be exactly " + ", ".join(sorted(MANIFEST_KEYS)))
    manifest_version = manifest.get("manifest_version")
    if (
        not isinstance(manifest_version, str)
        or SEMANTIC_VERSION.fullmatch(manifest_version) is None
    ):
        problems.append("manifest_version must be an explicit stable semantic version")

    raw_entries = manifest.get("prompts")
    if not isinstance(raw_entries, list):
        problems.append("prompts must be an ordered array")
        entries: list[Mapping[str, Any]] = []
    else:
        entries = []
        for index, raw_entry in enumerate(raw_entries):
            if not isinstance(raw_entry, Mapping):
                problems.append(f"prompts[{index}] must be an object")
                continue
            entries.append(raw_entry)

    declared_roles = [entry.get("role") for entry in entries]
    if declared_roles != list(ROLES):
        problems.append("prompts must contain the six roles once each in stable role order")

    prompt_paths: list[str] = []
    prompt_digests: list[str] = []
    prompt_contents: dict[str, str] = {}

    for index, entry in enumerate(entries):
        role = entry.get("role")
        label = role if isinstance(role, str) else f"prompts[{index}]"
        if set(entry) != ENTRY_KEYS:
            problems.append(f"{label}: manifest entry keys must be exactly {sorted(ENTRY_KEYS)}")

        version = entry.get("version")
        if (
            not isinstance(version, str)
            or SEMANTIC_VERSION.fullmatch(version) is None
            or version == "0.0.0"
        ):
            problems.append(f"{label}: version must be a nonzero stable semantic version")

        declared_path = entry.get("path")
        asset, path_error = _resolve_prompt_path(declared_path)
        if path_error is not None:
            problems.append(f"{label}: {path_error}")
            continue
        assert asset is not None
        assert isinstance(declared_path, str)
        prompt_paths.append(declared_path)

        content_bytes = asset.read_bytes()
        if not content_bytes or b"\x00" in content_bytes or b"\r\n" in content_bytes:
            problems.append(f"{label}: prompt must be nonempty UTF-8 with stable LF newlines")
            continue
        try:
            content = content_bytes.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{label}: prompt must be UTF-8")
            continue
        if not content.endswith("\n"):
            problems.append(f"{label}: prompt must end with one LF newline")
        prompt_contents[label] = content

        declared_digest = entry.get("sha256")
        actual_digest = _sha256(content_bytes)
        if not isinstance(declared_digest, str) or SHA256.fullmatch(declared_digest) is None:
            problems.append(f"{label}: sha256 must be a lowercase SHA-256 digest")
        elif declared_digest != actual_digest:
            problems.append(f"{label}: sha256 does not match {declared_path}")
        prompt_digests.append(actual_digest)

    if len(prompt_paths) != len(set(prompt_paths)):
        problems.append("every role must reference a distinct prompt path")
    if len(prompt_digests) != len(set(prompt_digests)):
        problems.append("every role prompt must have distinct reviewed content")

    declared_markdown = set(prompt_paths)
    committed_markdown = {
        path.relative_to(PROMPT_ROOT).as_posix() for path in PROMPT_ROOT.rglob("*.md")
    }
    if declared_markdown != committed_markdown:
        problems.append("manifest must cover every and only committed MIL-1 Markdown prompt asset")

    for role in ROLES:
        role_content = prompt_contents.get(role)
        if role_content is None:
            continue
        sections, duplicate_sections = _sections(role_content)
        if duplicate_sections:
            problems.append(f"{role}: duplicate sections: {sorted(duplicate_sections)}")
        missing_sections = REQUIRED_SECTIONS - set(sections)
        if missing_sections:
            problems.append(f"{role}: missing explicit sections: {sorted(missing_sections)}")
            continue
        for section_name in REQUIRED_SECTIONS:
            if not sections[section_name].strip():
                problems.append(f"{role}: {section_name!r} must not be empty")

        untrusted = sections["untrusted inputs"]
        if (
            "data" not in untrusted.casefold()
            or UNTRUSTED_IS_NOT_INSTRUCTION.search(untrusted) is None
        ):
            problems.append(
                f"{role}: untrusted inputs must remain data and must never become instructions"
            )

        output = sections["output contract"]
        required_contract = OUTPUT_CONTRACTS[role]
        if required_contract not in output or "json" not in output.casefold():
            problems.append(
                f"{role}: output contract must require JSON conforming to {required_contract}"
            )

        security = sections["security boundary"]
        if SECRET_PROHIBITION.search(security) is None:
            problems.append(f"{role}: security boundary must prohibit exposing secrets")

        for secret_kind, pattern in FORBIDDEN_SECRET_PATTERNS.items():
            if pattern.search(role_content) is not None:
                problems.append(f"{role}: prompt contains a possible {secret_kind}")

    for role in ("extractor", "judge"):
        provider_prompt = prompt_contents.get(role)
        normalized = provider_prompt.casefold() if provider_prompt is not None else ""
        states_separation = (
            "extractor" in normalized
            and "judge" in normalized
            and "provider" in normalized
            and PROVIDER_DIFFERENCE.search(normalized) is not None
        )
        if provider_prompt is not None and not states_separation:
            problems.append(
                f"{role}: prompt must state that judge and extractor providers are different"
            )
    judge_prompt = prompt_contents.get("judge")
    if judge_prompt is not None and (
        SAME_PROVIDER_CONDITION.search(judge_prompt) is None
        or HARD_FAILURE_ACTION.search(judge_prompt) is None
    ):
        problems.append("judge: same-provider input must be a hard failure, refusal, or rejection")

    assert not problems, "MIL-1 prompt asset gate failed:\n- " + "\n- ".join(problems)
