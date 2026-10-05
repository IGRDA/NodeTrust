"""Source-free planning and progress comparison for evidence-gap research."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urldefrag, urljoin, urlsplit

from nodetrust_contracts import WorkbenchRun
from nodetrust_orchestration import RunStore
from nodetrust_orchestration.knowledge import retained_documents


class _Links(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.url = ""
        self.label: list[str] = []
        self.links: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self.url = urljoin(self.base, dict(attrs).get("href") or "")
            self.label = []

    def handle_data(self, data: str) -> None:
        if self.url:
            self.label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.url:
            url = urldefrag(self.url)[0]
            if urlsplit(url).scheme in {"http", "https"} and len(self.links) < 500:
                self.links[url] = " ".join(" ".join(self.label).split())[:200]
            self.url = ""


def follow_up_context(store: RunStore, run: WorkbenchRun) -> dict[str, Any] | None:
    # A retry through the ordinary form retains the scope of the same follow-up question.
    for _ in range(12):
        execution = run.execution_config.model_dump(mode="json") if run.execution_config else {}
        context = execution.get("research_follow_up")
        if isinstance(context, dict):
            return context
        if not run.request.parent_run_id:
            break
        parent = store.get(run.request.parent_run_id)
        if parent.request.question != run.request.question:
            break
        run = parent
    return None


def discovery_leads(
    store: RunStore, run: WorkbenchRun, context: Mapping[str, Any]
) -> list[dict[str, str]]:
    if run.request.source_mode == "urls":
        return [{"url": url, "label": "Supplied source"} for url in run.request.urls]
    leads = {url: "Prior citation" for url in [*run.request.urls, *context.get("source_urls", [])]}
    prior_runs = {str(context["proposal_run_id"]): store.get(str(context["proposal_run_id"]))}
    ancestor = run
    for _ in range(12):
        if not ancestor.request.parent_run_id:
            break
        parent = store.get(ancestor.request.parent_run_id)
        if parent.request.question != run.request.question:
            break
        prior_runs[parent.run_id] = parent
        ancestor = parent
    for identifier, prior in prior_runs.items():
        for document in retained_documents(store, identifier).values():
            leads.setdefault(document["url"], "Previously retrieved source")
            parser = _Links(document["url"])
            parser.feed(str(document.get("raw_text", "")))
            leads.update(parser.links)
        if prior.result:
            for finding in prior.result.model_dump(mode="json").get("findings", []):
                leads[finding["url"]] = finding["statement"][:200]
    words = set(
        re.findall(
            r"\w{4,}",
            " ".join(
                str(finding["statement"])
                for objective in context["objectives"]
                for finding in objective["findings"]
            ).casefold(),
        )
    ) - {"chief", "executive", "officer", "current", "company", "president", "identified", "source"}
    ranked = sorted(
        leads,
        key=lambda url: -len(
            words & set(re.findall(r"\w{4,}", (url + " " + leads[url]).casefold()))
        ),
    )
    return [{"url": url, "label": leads[url]} for url in ranked[:120]]


def _finding_key(finding: Mapping[str, Any]) -> tuple[str, str]:
    # Rewording an assertion does not make the same cited passage stronger evidence.
    return urldefrag(str(finding["url"]))[0].rstrip("/"), " ".join(str(finding["quote"]).split())


def missing_parties(quote: str, parties: list[str]) -> list[str]:
    def words(value: str) -> set[str]:
        return set(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))

    quoted = words(quote)
    return [name for name in parties if not words(name).issubset(quoted)]


def describe_progress(
    report: dict[str, Any], context: Mapping[str, Any], queries: list[str]
) -> None:
    previous = {_finding_key(row) for row in context["previous_findings"]}
    findings = report["findings"]
    novel = [row for row in findings if _finding_key(row) not in previous]
    unchanged = len(findings) - len(novel)
    report["findings"] = novel
    report["research_progress"] = {
        "proposal_run_id": context["proposal_run_id"],
        "original_question": context["original_question"],
        "objectives": [
            {"title": item["title"], "instruction": item["instruction"]}
            for item in context["objectives"]
        ],
        "new_findings": len(novel),
        "unchanged_findings": unchanged,
        "queries": queries,
        "status": "new_evidence" if novel else "no_new_evidence",
    }
    if not novel:
        report["answer"] = (
            "This follow-up did not find stronger supporting evidence. The previous database proposal is unchanged."
        )
        report["open_questions"] = list(
            dict.fromkeys(
                [
                    *report["open_questions"],
                    "Add a more specific primary source or broaden the permitted research sources before retrying. Repeating the same evidence will not resolve these gaps.",
                ]
            )
        )
