"""Coordinate bounded research tasks without giving the planner source content."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence
from typing import Any

from nodetrust_contracts import BrainPlan, ResearchRunRequest, WorkbenchRun
from nodetrust_models.recordings import ModelTransportFailure
from nodetrust_orchestration import RunStore
from nodetrust_orchestration.knowledge import retained_documents

from .workbench import (
    ModelCalls,
    ResearchSource,
    _extract_with_one_retry,
    _failure_reason,
    run_research,
)


def _validated_plan(output: dict[str, Any]) -> BrainPlan:
    """A plan that misses the schema is malformed model output, retried like any other."""
    try:
        return BrainPlan.model_validate(output)
    except ValueError:
        raise ModelTransportFailure(
            "malformed", "the coordinator's plan did not match the plan schema"
        ) from None


def run_brain(
    store: RunStore, run: WorkbenchRun, sources: ResearchSource, models: ModelCalls
) -> None:
    request, run_id = run.request, run.run_id
    started = time.monotonic()
    deadline = started + request.max_seconds
    result: dict[str, Any] = {"tasks": [], "child_run_ids": [], "accepted_facts": []}

    def finish(status: str, message: str, error: str | None = None) -> None:
        result.update(
            summary=message, wall_seconds=round(time.monotonic() - started, 3), usage=models.usage
        )
        store.event(run_id, "coordinator", status, message)
        store.finish(run_id, status, result=result, error=error)

    try:
        if store.cancelled(run_id):
            finish("cancelled", "Investigation stopped before planning.")
            return
        previous: dict[str, Any] | None = None
        knowledge: dict[str, list[Any]] = {"known": [], "read_urls": []}
        if request.parent_run_id:
            parent = store.get(request.parent_run_id)
            previous = {"objective": parent.request.question, "status": parent.status}
            parent_result = parent.result.model_dump(mode="json") if parent.result else {}
            # Established facts and read pages accumulate across turns; a turn cannot lose them.
            knowledge = {
                "known": list((parent_result.get("knowledge") or {}).get("known", [])),
                "read_urls": list((parent_result.get("knowledge") or {}).get("read_urls", [])),
            }
            coverage = parent_result.get("coverage")
            if coverage:
                # The coordinator sees which parts are open and their open questions, never the
                # evidence behind the answered ones: it plans, it does not read sources.
                previous["open_parts"] = [
                    {"part": row["purpose"], "state": row["state"], "open_questions": row.get("open_questions", [])}
                    for row in coverage
                    if row["state"] != "answered"
                ]
                previous["answered_parts"] = [
                    row["purpose"] for row in coverage if row["state"] == "answered"
                ]
        store.event(
            run_id, "coordinator", "planning", "Breaking the objective into research tasks."
        )
        planner_model = request.coordinator_model_id or request.model_id
        plan_prompt = (
            "Plan research for the user's objective. Return concise task assignments and their purpose, "
            "not an answer or private reasoning. You cannot fetch sources or inspect evidence. "
            "Use the configured researcher; combine related questions to avoid duplicate work. "
            "If previous_turn.open_parts is present, this is a follow-up: each task must ask ONLY "
            "the listed open_questions of an open part (quote them precisely), never re-ask facts "
            "the earlier turn already established or anything in answered_parts, and prefer "
            "different kinds of sources (official registers, regulators, filings, the company's "
            "own site). Fewer, narrower tasks are better than repeating broad ones. "
            "The tasks share one time, document and cost budget. No tools.\n"
            + json.dumps(
                {
                    "objective": request.question,
                    "previous_turn": previous,
                    "maximum_tasks": min(request.max_tasks or 3, request.max_documents),
                    "researcher": {
                        "strategy": request.strategy,
                        "source_mode": request.source_mode,
                        "instructions": request.researcher_instructions,
                    },
                }
            )
        )
        def coordinator_event(role: str, kind: str, message: str, data: dict[str, Any]) -> None:
            store.event(run_id, "coordinator", kind, message, data)

        plan = _extract_with_one_retry(
            lambda: _validated_plan(
                models.complete(
                    planner_model,
                    "planner",
                    plan_prompt,
                    BrainPlan,
                    timeout=max(1, int(deadline - time.monotonic())),
                )
            ),
            coordinator_event,
        )
        maximum = min(request.max_tasks or 3, request.max_documents)
        if len(plan.tasks) > maximum:
            raise ValueError("Coordinator exceeded the task limit")
        result["plan"] = plan.model_dump(mode="json")
        earlier = {key: list(values) for key, values in knowledge.items()}
        store.event(run_id, "coordinator", "plan", plan.summary, result["plan"])
        remaining_documents = request.max_documents
        for index, task in enumerate(plan.tasks):
            remaining_seconds = int(deadline - time.monotonic())
            if store.cancelled(run_id) or remaining_seconds < 10 or remaining_documents < 1:
                break
            child_request = ResearchRunRequest.model_validate(
                {
                    **request.model_dump(mode="json"),
                    "workflow": "research",
                    "coordinator_model_id": None,
                    "question": task.question,
                    "parent_run_id": run_id,
                    "conversation_id": request.conversation_id or run_id,
                    "idempotency_key": f"{run_id}:research:{index}",
                    # A fair share of what is left: early tasks must not starve later ones.
                    "max_seconds": max(10, remaining_seconds // (len(plan.tasks) - index)),
                    "max_documents": max(1, remaining_documents // (len(plan.tasks) - index)),
                }
            )
            execution = run.execution_config.model_dump(mode="json") if run.execution_config else {}
            if earlier["known"] or earlier["read_urls"]:
                # The researcher (which may see evidence) builds on what earlier turns established
                # and does not fetch their pages again. Tasks of this turn may share pages.
                execution["brain_follow_up"] = {
                    "known": earlier["known"][-40:],
                    "read_urls": earlier["read_urls"][-200:],
                }
            child = store.submit(child_request, execution_config=execution or None)
            result["child_run_ids"].append(child.run_id)
            store.event(
                run_id,
                "coordinator",
                "delegation",
                task.question,
                {
                    "child_run_id": child.run_id,
                    "purpose": task.purpose,
                    "agent": "researcher",
                },
            )
            # Persist links before execution so interrupted investigations remain navigable.
            store.finish(run_id, "running", result=result)
            if store.claim(child.run_id):
                run_research(store, child, sources, models)
            for activity in store.events(child.run_id):
                if activity["kind"] == "knowledge_proposal":
                    store.event(
                        run_id,
                        "knowledge_steward",
                        "knowledge_proposal",
                        activity["message"],
                        {**activity["data"], "child_run_id": child.run_id},
                    )
            completed = store.get(child.run_id)
            report = completed.result.model_dump(mode="json") if completed.result else {}
            remaining_documents -= int(report.get("document_attempts", 0))
            _learn(knowledge, report, list(retained_documents(store, child.run_id)))
            outcome = {
                "child_run_id": child.run_id,
                "question": task.question,
                "purpose": task.purpose,
                "status": completed.status,
                "documents": int(report.get("documents_count", 0)),
                "findings": len(report.get("findings", [])),
                "open_questions": len(report.get("open_questions", [])),
                "open_question_texts": [
                    question
                    for question in report.get("open_questions", [])
                    if _substantive(str(question), request.research_focus or [])
                ][:6],
                "error": completed.error,
            }
            result["tasks"].append(outcome)
            store.event(
                run_id, "researcher", "task_result", "Research returned to Company Brain.", outcome
            )
            store.finish(run_id, "running", result=result)
            if _search_outage(outcome):
                # Every task shares the same search route; launching the rest would fail alike.
                break
        tasks = result["tasks"]
        result["coverage"] = _coverage(plan.tasks, tasks)
        result["knowledge"] = knowledge
        if store.cancelled(run_id):
            finish("cancelled", "Investigation stopped. Completed research remains available.")
        elif any(_search_outage(task) for task in tasks):
            finish(
                "partial",
                f"Stopped: {next(t['error'] for t in tasks if _search_outage(t))} "
                f"{len(tasks)} of {len(plan.tasks)} parts were attempted. Retry, add pages you found "
                "with “Add from a link”, or add the company from the official register.",
            )
        elif len(tasks) != len(plan.tasks) or any(t["status"] != "completed" for t in tasks):
            finish("partial", _gap_message(result["coverage"]))
        else:
            finish(
                "completed",
                f"All {len(tasks)} research tasks returned. Review their evidence-linked reports below.",
            )
    except Exception as error:
        finish(
            "failed",
            "Coordination failed. Retained tasks and activity remain available.",
            _failure_reason(error)
            if isinstance(error, ModelTransportFailure)
            else type(error).__name__,
        )


def _search_outage(task: dict[str, Any]) -> bool:
    return not task.get("documents") and str(task.get("error") or "").startswith(
        "Web search is unavailable"
    )


def _coverage(planned: list[Any], tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One line per part of the objective: answered, partly answered or not found, and why."""
    rows = []
    for index, task in enumerate(planned):
        done = tasks[index] if index < len(tasks) else None
        open_questions: list[str] = list(done.get("open_question_texts", [])) if done else []
        if done is None:
            state, reason = "not_started", "Not researched: the investigation stopped first."
        elif done["findings"] and not open_questions:
            state, reason = "answered", f"{done['findings']} cited findings."
        elif done["findings"]:
            state = "partly"
            reason = f"{done['findings']} cited findings; {len(open_questions)} open question" + (
                "" if len(open_questions) == 1 else "s"
            ) + "."
        else:
            state = "not_found"
            reason = done.get("error") or (
                "No usable source was found." if not done["documents"]
                else f"{done['documents']} sources read, but none supported an answer."
            )
            open_questions = open_questions or [task.question]
        rows.append(
            {
                "question": task.question,
                "purpose": task.purpose,
                "state": state,
                "reason": reason,
                "open_questions": open_questions,
                "child_run_id": done["child_run_id"] if done else None,
            }
        )
    return rows


# Every report restates that no single run is a complete EU/US/UK/UN screening. That is a
# standing caveat, not a question a follow-up could answer, unless sanctions were asked about.
_SCREENING_CAVEAT = re.compile(
    r"(\bEU\b.*\bUS\b.*\bUK\b.*\bUN\b)|no documents or (no )?matches|all-clear|"
    r"not (a )?complete (sanctions )?screening",
    re.IGNORECASE,
)
# The researcher's own status notes are never questions anyone could research.
_STATUS_NOTE = re.compile(
    r"no verified source quotes|no complete evidence-backed answer|web search is unavailable|"
    r"earlier findings were no longer on the re-read pages",
    re.IGNORECASE,
)
# Asking for a second source for something already found is not missing information: one
# entailed source is enough to add a fact, so Continue does not re-research answered parts.
_CORROBORATION_ONLY = re.compile(r"\b(independent(ly)?\s+)?corroborat", re.IGNORECASE)


def _substantive(question: str, focus: Sequence[str]) -> bool:
    if not question.strip() or _STATUS_NOTE.search(question) or _CORROBORATION_ONLY.search(question):
        return False
    return bool({"sanctions", "enforcement"} & set(focus)) or not _SCREENING_CAVEAT.search(question)


def _learn(knowledge: dict[str, list[Any]], report: dict[str, Any], urls: list[str]) -> None:
    known = {item["statement"] for item in knowledge["known"]}
    for finding in report.get("findings", []):
        statement = str(finding.get("statement", "")).strip()
        if statement and statement not in known:
            knowledge["known"].append({"statement": statement, "url": finding.get("url")})
            known.add(statement)
    seen = set(knowledge["read_urls"])
    knowledge["read_urls"].extend(url for url in urls if url not in seen)


def _gap_message(coverage: list[dict[str, Any]]) -> str:
    counts = {state: sum(row["state"] == state for row in coverage) for state in
              ("answered", "partly", "not_found", "not_started")}
    parts = [
        f"{counts[state]} {label}"
        for state, label in (
            ("answered", "answered"),
            ("partly", "partly answered"),
            ("not_found", "not found"),
            ("not_started", "not started"),
        )
        if counts[state]
    ]
    message = f"{len(coverage)} parts: " + ", ".join(parts)
    missing = [row["purpose"] for row in coverage if row["state"] in {"not_found", "not_started"}]
    if missing:
        message += ". Not found: " + "; ".join(missing)
    return message + ". Use “Continue researching” to target only what is still open."
