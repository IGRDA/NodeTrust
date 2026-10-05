"""Prepare or submit bounded historical source batches. Never run during setup."""

from __future__ import annotations

import argparse
import hashlib
import json
import tomllib
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


def build_plan(manifest: Mapping[str, Any], start: date, end: date) -> dict[str, Any]:
    if start > end or end > datetime.now(UTC).date():
        raise ValueError("Require start <= end <= today")
    documents = []
    gaps = []
    for row in manifest.get("document", []):
        published = row.get("published_at") or row.get("published")
        if not published:
            gaps.append({"locator": row.get("locator"), "reason": "No historical publication date"})
            observed = row.get("fetched")
            if not observed:
                continue
        else:
            observed = published
        day = date.fromisoformat(str(observed)[:10])
        if start <= day <= end:
            documents.append(
                {
                    "url": row["locator"],
                    "published_at": str(published) if published else None,
                    "observed_at": str(observed),
                    "expected_sha256": row.get("sha256"),
                }
            )
    for group in manifest.get("group", []):
        gaps.append(
            {
                "group": group.get("id"),
                "reason": "Current registry state does not establish historical daily coverage",
            }
        )
    identity = {
        "start": str(start),
        "end": str(end),
        "documents": documents,
        "manifest_version": manifest.get("corpus_version"),
    }
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return {
        **identity,
        "plan_digest": digest,
        "coverage_gaps": gaps,
        "documents_count": len(documents),
        "prepared_at": datetime.now(UTC).isoformat(),
        "mode": "plan",
    }


def apply_plan(
    plan: Mapping[str, Any],
    submit: Callable[[dict[str, Any]], Mapping[str, Any]],
    *,
    checkpoint: Path,
    max_documents: int,
    model_id: str,
    judge_model_id: str,
    max_cost_usd: float | None,
) -> dict[str, Any]:
    if not 1 <= max_documents <= 150:
        raise ValueError("max_documents must be between 1 and 150")
    done: dict[str, Any] = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}
    if done and done.get("plan_digest") != plan["plan_digest"]:
        raise ValueError("Checkpoint belongs to a different population plan")
    done.setdefault("plan_digest", plan["plan_digest"])
    done.setdefault("batches", {})
    documents = plan["documents"]
    for offset in range(0, len(documents), max_documents):
        key = f"{plan['plan_digest']}:{offset}"
        if key in done["batches"]:
            continue
        batch = documents[offset : offset + max_documents]
        request = {
            "question": f"Extract evidence-backed company changes effective between {plan['start']} and {plan['end']}. Preserve explicit effective and publication dates; do not infer missing history.",
            "source_mode": "urls",
            "urls": [row["url"] for row in batch],
            "source_constraints": {
                row["url"]: {
                    "expected_sha256": row["expected_sha256"],
                    "published_at": row["published_at"],
                }
                for row in batch
            },
            "strategy": "focused",
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "output_mode": "ingest",
            "max_seconds": 300,
            "max_documents": max_documents,
            "max_cost_usd": max_cost_usd,
            "parent_run_id": None,
            "conversation_id": None,
            "idempotency_key": key,
        }
        result = dict(submit(request))
        done["batches"][key] = {
            "submission": result,
            "sources": batch,
            "submitted_at": datetime.now(UTC).isoformat(),
        }
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        temporary = checkpoint.with_suffix(".tmp")
        temporary.write_text(json.dumps(done, indent=2))
        temporary.replace(checkpoint)
    return {
        **done,
        "mode": "submitted",
        "coverage_gaps": plan["coverage_gaps"],
        "notice": "Submission is not acceptance; inspect each run for adjudication and committed fact IDs.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, default=None)
    parser.add_argument(
        "--manifest", type=Path, default=Path("packages/sources/fixtures/corpus/manifest.toml")
    )
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--checkpoint", type=Path, default=Path("artifacts/population-checkpoint.json")
    )
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--model", default="codex")
    parser.add_argument("--judge", default="claude")
    parser.add_argument("--max-cost-usd", type=float)
    args = parser.parse_args()
    manifest = tomllib.loads(args.manifest.read_text())
    plan = build_plan(manifest, args.start, args.end or datetime.now(UTC).date())
    if not args.apply:
        print(json.dumps(plan, indent=2))
        return

    def submit(payload: dict[str, Any]) -> Mapping[str, Any]:
        request = Request(
            args.api.rstrip("/") + "/workbench/runs",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=30) as response:
            value: dict[str, Any] = json.load(response)
        return value

    report = apply_plan(
        plan,
        submit,
        checkpoint=args.checkpoint,
        max_documents=args.batch_size,
        model_id=args.model,
        judge_model_id=args.judge,
        max_cost_usd=args.max_cost_usd,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
