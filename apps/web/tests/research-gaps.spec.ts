import { expect, test } from "playwright/test";
import type { WorkbenchRun } from "../../../packages/contracts-codegen/generated/typescript/index";

for (const scenario of ["new", "unchanged", "legacy"] as const) {
  test(`missing evidence follow-up: ${scenario}`, async ({ page }) => {
    const parentId = "73000000-0000-4000-8000-000000000001";
    const id = "73000000-0000-4000-8000-000000000002";
    const nextId = "73000000-0000-4000-8000-000000000003";
    const question = "Who runs Example?";
    const run: WorkbenchRun = {
      run_id: id, status: "partial", config_hash: "a".repeat(64), error: null,
      created_at: "2026-09-20T10:00:00Z", updated_at: "2026-09-20T10:00:00Z",
      request: {
        question: scenario === "legacy" ? `Find the missing evidence for this database proposal.\n${JSON.stringify({ question, decisions: [{ internal: "never show this" }] })}` : `Find stronger evidence: ${question}`,
        source_mode: "web", urls: [], strategy: "focused", model_id: "one", judge_model_id: "two", output_mode: "preview", max_seconds: 120,
        max_documents: 4, max_cost_usd: null, parent_run_id: parentId, conversation_id: parentId, idempotency_key: "followup",
      },
      result: { answer: "Follow-up result", findings: [], open_questions: [], ...(scenario !== "legacy" ? {
        research_progress: { proposal_run_id: parentId, original_question: question, new_findings: scenario === "new" ? 1 : 0, unchanged_findings: 2,
          status: scenario === "new" ? "new_evidence" : "no_new_evidence", objectives: [{ title: "Identify the parties", instruction: "Find a passage naming both parties and their relationship." }] },
      } : {}) },
    };
    const parent = { ...run, run_id: parentId, request: { ...run.request, question, parent_run_id: null } };
    let restarts = 0;
    await page.route("**/api/v1/workbench/**", async route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/research-missing-information")) {
        expect(path).toContain(`/runs/${parentId}/`);
        expect(route.request().method()).toBe("POST");
        restarts++;
        await route.fulfill({ json: { ...run, run_id: nextId, status: "queued", result: null, request: { ...run.request, question: `Find stronger evidence: ${question}` } } });
        return;
      }
      if (path.endsWith("/proposal")) { await route.fulfill({ status: 404, json: { detail: "No findings" } }); return; }
      await route.fulfill({ json: path.endsWith("/config") ? { worker_ready: true, ingestion_ready: true, models: [{ id: "one", provider: "a", available: true }, { id: "two", provider: "b", available: true }] }
        : path.endsWith("/events") || path.endsWith("/sources") ? [] : path.endsWith("/runs") ? [run, parent] : path.endsWith(parentId) ? parent : run });
    });
    await page.goto(`/research?run=${id}`);
    if (scenario === "legacy") {
      await expect(page.getByText("never show this", { exact: false })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Retry with these settings" })).toHaveCount(0);
      await page.getByRole("button", { name: "Restart focused follow-up" }).click();
      await expect(page).toHaveURL(new RegExp(nextId));
      expect(restarts).toBe(1);
    } else {
      const progress = page.getByRole("region", { name: "Follow-up research progress" });
      await expect(progress).toContainText(`${scenario === "new" ? 1 : 0} new supporting passages · 2 repeated passages excluded`);
      await expect(progress).toContainText(scenario === "new" ? "prepare the proposal" : "No stronger evidence was found");
      await progress.getByText("Evidence we looked for").click();
      await expect(progress).toContainText("both parties");
      await expect(progress.getByRole("link", { name: "Open original proposal" })).toHaveAttribute("href", `/research?run=${parentId}`);
    }
  });
}
