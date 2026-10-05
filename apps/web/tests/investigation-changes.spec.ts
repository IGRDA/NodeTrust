import { expect, test, type Page } from "playwright/test";
import { approvalHeading, currentTasks, qualifierText } from "../src/workbench/InvestigationChanges";

/**
 * The Company Brain "Database changes" panel, against a mocked workbench API. Two prepared
 * batches touch the same company: confirming the first invalidates the second, which must be
 * re-checked and returned for review rather than failing or being forced through.
 */

const conversation = "c0000000-0000-4000-8000-000000000001";
const brain = "b0000000-0000-4000-8000-000000000001";
const first = "a0000000-0000-4000-8000-000000000001";
const second = "a0000000-0000-4000-8000-000000000002";
const company = "e0000000-0000-4000-8000-000000000001";

function run(id: string, question: string, workflow = "research") {
  return {
    run_id: id,
    status: "partial",
    config_hash: "a".repeat(64),
    error: null,
    created_at: "2026-09-25T10:00:00Z",
    updated_at: "2026-09-25T10:05:00Z",
    request: {
      question, workflow, source_mode: "web", urls: [], strategy: "focused", model_id: "one",
      judge_model_id: "two", output_mode: "preview", max_seconds: 300, max_documents: 5,
      max_cost_usd: null, parent_run_id: workflow === "brain" ? null : brain,
      conversation_id: conversation, idempotency_key: id, target_entity_ref: company,
      target_entity_type: "Company",
    },
    result: workflow === "brain" ? { coverage: [], tasks: [] } : { findings: [] },
  };
}

function proposal(id: string, status: string, subject: string, error: string | null = null) {
  return {
    run_id: id,
    status,
    proposal_hash: `hash-${id}`,
    decision: "",
    rollback_plan: "",
    blockers: [],
    ingestion_run_id: `ingest-${id}`,
    findings: [
      {
        statement: `${subject} is linked to Example SA`,
        quote: `${subject} and Example SA.`,
        url: "https://example.com/page",
        fetched_at: "2026-09-25T10:00:00Z",
        published_at: null,
        document_version_id: "d",
        ingestion_eligible: true,
      },
    ],
    transaction: {
      batch_hash: `batch-${id}-${status}`,
      status,
      expires_at: "2099-01-01T00:00:00Z",
      graph_status: "not_applicable",
      follow_up_count: 0,
      error,
      decisions: [],
      changes: [
        {
          fact_id: `fact-${id}`, version_no: 1, change_op: "create", subject_id: `person-${id}`,
          subject_label: subject, predicate: "OWNS", object_id: company, identity_state: "candidate",
        },
      ],
    },
  };
}

async function workbench(page: Page) {
  const state: Record<string, ReturnType<typeof proposal>> = {
    [first]: proposal(first, "prepared", "Jane Roe"),
    [second]: proposal(second, "prepared", "John Roe"),
  };
  const actions: string[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    if (path === `/entities/${company}/properties`) {
      return route.fulfill({ json: { entity: { label: "EXAMPLE SA" } } });
    }
    if (path === "/workbench/config") {
      return route.fulfill({ json: { worker_ready: true, ingestion_ready: true, models: [], langfuse_url: "" } });
    }
    if (path === "/workbench/runs") {
      return route.fulfill({ json: [run(brain, "Research Example SA", "brain"), run(first, "Owners"), run(second, "Other owners")] });
    }
    const match = /^\/workbench\/runs\/([^/]+)(\/proposal|\/events)?$/.exec(path);
    if (match && match[2] === "/events") return route.fulfill({ json: [] });
    if (match && match[2] === "/proposal") {
      const id = match[1] as string;
      if (route.request().method() === "POST") {
        const action = (route.request().postDataJSON() as { action: string }).action;
        actions.push(`${action}:${id}`);
        const current = state[id]!;
        if (action === "confirm" && id === first) state[id] = proposal(id, "committed", "Jane Roe");
        // Confirming the first batch changed knowledge the second was validated against.
        if (action === "confirm" && id === second) state[id] = proposal(id, "prepared", "John Roe", "Related knowledge changed; prepare and review a new batch");
        if (action === "cancel") state[id] = { ...current, status: "cancelled" };
        if (action === "prepare") state[id] = proposal(id, "prepared", "John Roe");
        return route.fulfill({ json: state[id] });
      }
      return route.fulfill({ json: state[match[1] as string] });
    }
    if (match) return route.fulfill({ json: run(match[1] as string, "Research Example SA", match[1] === brain ? "brain" : "research") });
    return route.fulfill({ status: 404, json: { detail: "not mocked" } });
  });
  return actions;
}

test("confirming overlapping batches re-checks the invalidated one instead of failing", async ({ page }) => {
  const actions = await workbench(page);
  await page.goto(`/brain?run=${brain}`);
  const panel = page.getByRole("region", { name: "Investigation database changes" });
  await expect(panel).toContainText("3 · Review");
  // The target company appears by name, not by its internal id.
  await expect(panel.locator("td", { hasText: "EXAMPLE SA" })).toHaveCount(2);

  await panel.getByRole("button", { name: "Confirm and add 2 changes" }).click();
  await expect(panel.getByRole("status")).toContainText("re-checked because related knowledge changed");
  expect(actions).toEqual([
    `confirm:${first}`,
    `confirm:${second}`,
    `cancel:${second}`,
    `prepare:${second}`,
  ]);
  await expect(panel).toContainText("Added to the database");
  await expect(panel).toContainText("Jane Roe · OWNS · EXAMPLE SA");
  await expect(panel.getByRole("button", { name: "Confirm and add 1 change" })).toBeVisible();
});

test("an analyst can confirm one reviewed task while leaving another prepared", async ({ page }) => {
  const actions = await workbench(page);
  await page.goto(`/brain?run=${brain}`);
  const panel = page.getByRole("region", { name: "Investigation database changes" });
  const firstReview = panel.locator(".change-review", { hasText: "Owners" }).first();
  await firstReview.getByRole("button", { name: "Confirm this batch (1 change)" }).click();
  await expect(panel).toContainText("Jane Roe · OWNS · EXAMPLE SA");
  await expect(panel.getByRole("button", { name: "Confirm and add 1 change" })).toBeVisible();
  expect(actions).toEqual([`confirm:${first}`]);
});

test("a task whose preparation failed is not prepared again by the bulk step", async ({ page }) => {
  const actions: string[] = [];
  const failed = {
    ...proposal(first, "failed", "Jane Roe"),
    transaction: null,
    decision: "Preparation failed before confirmation: These findings contain no supported entity relationships to add.",
  };
  const ready = { ...proposal(second, "proposed", "John Roe"), transaction: null, ingestion_run_id: null };
  const state: Record<string, unknown> = { [first]: failed, [second]: ready };
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/workbench/config") {
      return route.fulfill({ json: { worker_ready: true, ingestion_ready: true, models: [], langfuse_url: "" } });
    }
    if (path === "/workbench/runs") {
      return route.fulfill({ json: [run(brain, "Research Example SA", "brain"), run(first, "Owners"), run(second, "Other owners")] });
    }
    const match = /^\/workbench\/runs\/([^/]+)(\/proposal|\/events)?$/.exec(path);
    if (match && match[2] === "/events") return route.fulfill({ json: [] });
    if (match && match[2] === "/proposal") {
      if (route.request().method() === "POST") {
        actions.push(`${(route.request().postDataJSON() as { action: string }).action}:${match[1]}`);
      }
      return route.fulfill({ json: state[match[1] as string] });
    }
    if (match) return route.fulfill({ json: run(match[1] as string, "Research Example SA", match[1] === brain ? "brain" : "research") });
    return route.fulfill({ status: 404, json: { detail: "not mocked" } });
  });
  await page.goto(`/brain?run=${brain}`);
  const panel = page.getByRole("region", { name: "Investigation database changes" });
  await expect(panel).toContainText("Could not be prepared");
  await expect(panel).toContainText("no supported entity relationships");
  await panel.getByRole("button", { name: "Prepare 1 task for review" }).click();
  await expect.poll(() => actions).toEqual([`prepare:${second}`]);
  await panel.getByRole("button", { name: "Try again from the same evidence" }).click();
  await expect.poll(() => actions).toEqual([`prepare:${second}`, `prepare:${first}`]);
});

test("current tasks replace a source task with its re-read in the same conversation", () => {
  const original = run(first, "Owners");
  const refresh = { ...run(second, "Owners"), status: "queued", request: {
    ...run(second, "Owners").request, source_mode: "urls", parent_run_id: first,
  } };
  expect(currentTasks([original, refresh, run(brain, "Research Example SA", "brain")], conversation).map(item => item.run_id)).toEqual([second]);
  expect(currentTasks([original, refresh], "another-conversation")).toEqual([]);
});

test("one approved website is named as one source", () => {
  expect(approvalHeading(1)).toBe("1 · Approve a website as a source");
  expect(approvalHeading(3)).toBe("1 · Approve 3 websites as sources");
});

test("review details show Repsol's role date and deal amount in full units", () => {
  // Regression: the UI hid 2004-10-27 and abbreviated 252500000 as 252.5M.
  expect(qualifierText({ valid_from: "2004-10-27", qualifiers: { role_title: "Chairman" } }))
    .toBe("Chairman · from 2004-10-27");
  expect(qualifierText({ valid_from: null, date_unknown_reason: "not_disclosed", qualifiers: {
    amount: 252500000, currency: "USD", transaction_status: "announced",
  } })).toBe("252,500,000 USD · announced · start date not disclosed");
});

// Regression: El Corte Inglés had three queued re-reads after website approval. The panel
// vanished because their predecessors were superseded before the new runs had proposals.
test("queued re-reads keep the database changes panel visible", async ({ page }) => {
  const refresh = { ...run(second, "Owners"), status: "queued", request: {
    ...run(second, "Owners").request, source_mode: "urls", parent_run_id: first,
  } };
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (path === "/workbench/config") return route.fulfill({ json: { worker_ready: true, ingestion_ready: true, models: [], langfuse_url: "" } });
    if (path === "/workbench/runs") return route.fulfill({ json: [run(brain, "Research Example SA", "brain"), run(first, "Owners"), refresh] });
    if (path === `/workbench/runs/${brain}`) return route.fulfill({ json: run(brain, "Research Example SA", "brain") });
    if (path.endsWith("/events")) return route.fulfill({ json: [] });
    if (path.endsWith("/proposal")) return route.fulfill({ status: 404, json: { detail: "Not ready" } });
    return route.fulfill({ status: 404, json: { detail: "not mocked" } });
  });
  await page.goto(`/brain?run=${brain}`);
  const panel = page.getByRole("region", { name: "Investigation database changes" });
  await expect(panel).toContainText("1 task is re-reading approved pages");
  await expect(panel).toContainText("Facts are written only when you confirm");
  await expect(panel).not.toContainText("Approve and re-read pages");
});
