import { expect, test } from "playwright/test";
import type {
  KnowledgeProposal,
  WorkbenchRun,
} from "../../../packages/contracts-codegen/generated/typescript/index";

for (const outcome of ["confirm", "cancel", "conflict", "research", "research-error", "refresh"] as const) {
  test(`prepared database batch: ${outcome}`, async ({ page }) => {
    const id = "71000000-0000-4000-8000-000000000001";
    const run: WorkbenchRun = {
      run_id: id,
      status: "completed",
      config_hash: "a".repeat(64),
      created_at: "2026-09-19T12:00:00Z",
      updated_at: "2026-09-19T12:00:00Z",
      error: null,
      request: {
        question: "Who owns Beta?",
        source_mode: "web",
        urls: [],
        strategy: "focused",
        model_id: "one",
        judge_model_id: "two",
        output_mode: "preview",
        max_seconds: 60,
        max_documents: 2,
        max_cost_usd: null,
        parent_run_id: null,
        conversation_id: null,
        idempotency_key: "fixture",
      },
      result: { answer: "Acme owns Beta", findings: [], open_questions: [] },
    };
    let proposal: KnowledgeProposal = {
      run_id: id,
      proposal_hash: "b".repeat(64),
      status: "proposed",
      ingestion_run_id: null,
      findings: [
        {
          statement: "Acme owns Beta",
          quote: "Acme owns Beta.",
          url: "https://example.org",
          document_version_id: "doc",
          fetched_at: run.created_at,
          published_at: null,
          ingestion_eligible: true,
        },
      ],
      blockers: [],
      decision: "Prepare changes before confirmation",
      rollback_plan: "Undo preserves evidence and history.",
    };
    const actions: string[] = [];
    const needsResearch = outcome.startsWith("research") || outcome === "refresh";
    const followUpId = "71000000-0000-4000-8000-000000000002";
    let followUpRequests = 0;
    await page.route("**/api/v1/workbench/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/sources")) { await route.fulfill({ json: [] }); return; }
      if (path.endsWith("/research-missing-information") || path.endsWith("/refresh-evidence")) {
        expect(route.request().method()).toBe("POST");
        followUpRequests += 1;
        await route.fulfill(outcome === "research-error"
          ? { status: 409, json: { detail: "No adjudication gaps are available for follow-up research" } }
          : { json: { ...run, run_id: followUpId, status: "queued", request: { ...run.request, parent_run_id: id } } });
        return;
      }
      if (path.endsWith("/proposal") && route.request().method() === "POST") {
        const command = route.request().postDataJSON();
        actions.push(command.action);
        if (command.action === "prepare") {
          proposal = {
            ...proposal,
            status: "prepared",
            ingestion_run_id: "child",
            decision: "Validation passed. Nothing has been added yet.",
            transaction: {
              batch_hash: "f".repeat(64),
              status: "prepared",
              expires_at: "2099-01-01T00:00:00Z",
              graph_status: "not_applicable",
              follow_up_count: 0,
              changes: needsResearch ? [] : [
                {
                  fact_id: "fact",
                  subject_id: "subject-uuid",
                  object_id: "object-uuid",
                  subject_label: "Acme",
                  object_label: "Beta",
                  predicate: "OWNS",
                  change_op: "create",
                  version_no: 1,
                },
              ],
              decisions: needsResearch
                ? [{ disposition: "abstain", reason_codes: ["entity_resolution_required"] }]
                : [{ disposition: "accept" }],
            },
          };
        } else {
          expect(command.batch_hash).toBe("f".repeat(64));
          const status =
            command.action === "cancel"
              ? "cancelled"
              : command.action === "undo"
                ? "undone"
                : "committed";
          proposal = {
            ...proposal,
            status: outcome === "conflict" ? "prepared" : status,
            transaction: {
              ...proposal.transaction!,
              status,
              graph_status: "synced",
              error:
                outcome === "conflict"
                  ? "Related knowledge changed; prepare and review a new batch"
                  : null,
            },
          };
        }
      }
      const data = path.endsWith("/proposal")
        ? proposal
        : path.endsWith("/config")
          ? {
              models: [
                { id: "one", provider: "a", model: "fixture", available: true },
                { id: "two", provider: "b", model: "fixture", available: true },
              ],
              worker_ready: true,
              ingestion_ready: true,
            }
          : path.endsWith("/events")
            ? []
            : path.endsWith("/runs")
              ? [run]
              : run;
      await route.fulfill({ json: data });
    });
    await page.goto(`/research?run=${id}`);
    await page
      .getByRole("button", { name: "Add to database", exact: true })
      .click();
    await expect(
      page.getByRole("heading", { name: "Database change preview" }),
    ).toBeVisible();
    if (!needsResearch) await expect(page.getByRole("cell", { name: "OWNS" })).toBeVisible();
    if (!needsResearch) {
      await expect(page.getByRole("cell", { name: "Acme", exact: true })).toBeVisible();
      await expect(page.getByRole("cell", { name: "Beta", exact: true })).toBeVisible();
    }
    expect(actions).toEqual(["prepare"]);
    await page.reload();
    if (needsResearch) {
      await expect(page.getByRole("button", { name: "Confirm database changes" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Record decisions only" })).toBeVisible();
      await page.getByRole("button", { name: outcome === "refresh" ? "Refresh evidence under current policies" : "Research missing information" }).click();
      if (outcome === "research-error") {
        await expect(page.getByRole("alert")).toContainText("No adjudication gaps");
        await expect(page.getByRole("button", { name: "Research missing information" })).toBeEnabled();
      } else {
        await expect(page).toHaveURL(new RegExp(`research\\?run=${followUpId}`));
      }
      expect(followUpRequests).toBe(1);
      expect(actions).toEqual(["prepare"]);
      return;
    }
    await expect(
      page.getByRole("button", { name: "Confirm database changes" }),
    ).toBeVisible();
    await page
      .getByRole("button", {
        name: outcome === "cancel" ? "Cancel" : "Confirm database changes",
        exact: true,
      })
      .click();
    if (outcome === "confirm") {
      await expect(
        page.getByText("PostgreSQL: committed. Graph: synchronized.", {
          exact: true,
        }),
      ).toBeVisible();
      await page.getByRole("button", { name: "Undo this batch" }).click();
      expect(actions).toEqual(["prepare", "confirm"]);
      await page.getByRole("button", { name: "Confirm undo" }).click();
      await expect(
        page.getByText("PostgreSQL: undone. Graph: synchronized.", {
          exact: true,
        }),
      ).toBeVisible();
      expect(actions).toEqual(["prepare", "confirm", "undo"]);
    } else if (outcome === "cancel") {
      await expect(page.locator(".knowledge-proposal > .section-heading .status")).toHaveText(
        "cancelled",
      );
      expect(actions).toEqual(["prepare", "cancel"]);
    } else {
      await expect(page.getByRole("alert")).toContainText(
        "Related knowledge changed",
      );
      await expect(
        page.getByRole("link", { name: "Research a correction" }),
      ).toBeVisible();
    }
  });
}
