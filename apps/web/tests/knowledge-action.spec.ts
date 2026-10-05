import { expect, test } from "playwright/test";
import type {
  WorkbenchRun,
  KnowledgeProposal,
} from "../../../packages/contracts-codegen/generated/typescript/index";

for (const supported of [true, false]) {
  test(`database action stays visible with ${supported ? "supported findings" : "an uncited answer"}`, async ({
    page,
  }) => {
    const id = "70000000-0000-4000-8000-000000000001";
    const finding = {
      statement: "Jane is CEO",
      quote: "Jane is CEO.",
      url: "https://example.org/leadership",
    };
    const run: WorkbenchRun = {
      run_id: id,
      status: "partial",
      config_hash: "a".repeat(64),
      created_at: "2026-09-19T12:00:00Z",
      updated_at: "2026-09-19T12:00:00Z",
      error: null,
      request: {
        question: "Who is CEO?",
        source_mode: "web",
        urls: [],
        strategy: "focused",
        model_id: "codex",
        judge_model_id: "claude",
        output_mode: "preview",
        max_seconds: 300,
        max_documents: 20,
        max_cost_usd: null,
        parent_run_id: null,
        conversation_id: null,
        idempotency_key: "fixture",
      },
      result: {
        answer: "Jane is CEO",
        findings: supported ? [finding] : [],
        open_questions: [],
        documents_count: 1,
      },
    };
    const proposal: KnowledgeProposal = {
      run_id: id,
      proposal_hash: "b".repeat(64),
      status: "proposed",
      decision: supported
        ? "Review these supported findings"
        : "More research is needed",
      findings: supported
        ? [
            {
              ...finding,
              document_version_id: "document",
              fetched_at: "2026-09-19T12:00:00Z",
              published_at: null,
              ingestion_eligible: true,
            },
          ]
        : [],
      blockers: supported
        ? ["Ingestion connection is not configured."]
        : ["No supported findings are available to add."],
      ingestion_run_id: null,
      rollback_plan:
        "Cancel before submission; correct committed facts with evidence.",
    };
    await page.route("**/api/v1/predicates", (route) => route.fulfill({ json: { predicates: [{ predicate_id: "HOLDS_ROLE_AT", display_label: "Holds role at" }, { predicate_id: "OWNS", display_label: "Owns" }] } }));
    await page.route("**/api/v1/workbench/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/sources")) { await route.fulfill({ json: [] }); return; }
      const body = path.endsWith("/config")
        ? {
            models: [
              {
                id: "codex",
                provider: "openai",
                model: "fixture",
                available: true,
              },
              {
                id: "claude",
                provider: "anthropic",
                model: "fixture",
                available: true,
              },
            ],
            worker_ready: true,
            ingestion_ready: false,
          }
        : path.endsWith("/proposal")
          ? proposal
          : path.endsWith("/events")
            ? []
            : path.endsWith("/runs")
              ? [run]
              : run;
      await route.fulfill({ json: body });
    });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`/research?run=${id}`);
    const action = page.getByRole("button", {
      name: "Add to database",
      exact: true,
    });
    await expect(action).toBeInViewport();
    const panel = page.locator(".research-outcome");
    const form = page.locator(".research-form");
    expect((await panel.boundingBox())!.y).toBeLessThan(
      (await form.boundingBox())!.y,
    );
    if (supported) {
      await action.click();
      await expect(
        page.getByRole("button", { name: "Prepare and validate" }),
      ).toBeDisabled();
      await expect(page.locator(".knowledge-proposal")).toContainText(
        "Ingestion connection is not configured",
      );
      await page.getByRole("button", { name: "Approve source…", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "Approve source" });
      await expect(dialog).toBeVisible();
      await expect(page).toHaveURL(new RegExp(`/research\\?run=${id}`));
      await expect(dialog.getByLabel("Terms or permission URL")).toHaveValue("https://example.org/");
      await expect(dialog.getByLabel("Relationships this source may support")).toHaveValues(["HOLDS_ROLE_AT", "OWNS"]);
      await expect(dialog.getByRole("button", { name: "Accept approval" })).toBeEnabled();
      await dialog.getByRole("button", { name: "Cancel" }).click();
      await expect(dialog).toHaveCount(0);
    } else {
      await expect(action).toBeDisabled();
      await expect(
        page.getByRole("heading", { name: "No verified findings to add yet" }),
      ).toBeVisible();
      await expect(
        page.getByRole("link", { name: "Research supporting evidence" }),
      ).toBeVisible();
      await expect(page.locator(".research-answer")).toContainText(
        "This answer has no verified citations",
      );
    }
  });
}
