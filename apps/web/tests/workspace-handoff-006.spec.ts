import { readFile } from "node:fs/promises";

import { expect, test, type Page } from "playwright/test";
import { openExportMenu } from "./fixtures/popovers";

/**
 * T005 / BEH-048 handoff acceptance.
 *
 * This is deliberately one unmocked tracer journey through the `004` workspace. Filtering is a
 * view over the working set, a saved investigation restores that set through the real API, and
 * the restored set remains exportable with retained-span citations. `route.fulfill` must not be
 * introduced here: agreeing with a browser fixture would not prove the delivered handoff.
 */

async function place(page: Page, term: string, result = term): Promise<void> {
  await page.getByLabel("Search companies, people and addresses").fill(term);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const match = page.locator(`.rail-result:has-text("${result}")`).first();
  await match.waitFor();
  await match.click();
  await page
    .locator("li", { has: match })
    .first()
    .locator(".rail-add")
    .click();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/);
}

async function graphSize(page: Page): Promise<{ nodes: number; relationships: number }> {
  const text = (await page.locator(".canvas-bar").textContent()) ?? "";
  return {
    nodes: Number(/(\d+) node/.exec(text)?.[1] ?? 0),
    relationships: Number(/(\d+) relationship/.exec(text)?.[1] ?? 0),
  };
}

test("BEH-048: a filtered working set can be saved, restored and exported with citations", async ({
  page,
}) => {
  test.setTimeout(60_000);

  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());
  await page.reload();
  await expect(page.getByTestId("canvas-filters")).toBeVisible();
  await place(page, "Apple Inc.");

  const complete = await graphSize(page);
  expect(complete.nodes).toBeGreaterThan(5);
  expect(complete.relationships).toBeGreaterThan(3);

  const apiCallsAfterLoad: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) apiCallsAfterLoad.push(request.url());
  });
  const people = page.locator('.filter-chip[data-filter="Person"]');
  await people.click();
  await expect(people).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("filter-hidden")).toContainText("Filtered view");
  const filtered = await graphSize(page);
  expect(filtered.nodes).toBeLessThan(complete.nodes);
  expect(filtered.relationships).toBeLessThan(complete.relationships);
  expect(apiCallsAfterLoad).toEqual([]);

  await page.getByTestId("investigation-name").fill("Apple handoff");
  await page.getByTestId("investigation-save").click();
  await expect(page.getByTestId("investigation-note")).toContainText("Saved “Apple handoff”");

  const restored = await page.context().newPage();
  await restored.goto("/");
  await restored.getByTestId("investigation-list-toggle").click();
  const saved = restored.getByTestId("investigation-item").filter({ hasText: "Apple handoff" });
  await expect(saved).toHaveCount(1);
  await saved.getByTestId("investigation-open").click();

  await expect(restored.locator(".canvas-bar")).toContainText(`${complete.nodes} nodes`, {
    timeout: 20_000,
  });
  expect(await graphSize(restored)).toEqual(complete);
  await expect(restored.getByTestId("filter-hidden")).toHaveCount(0);

  const downloadStarted = restored.waitForEvent("download", { timeout: 30_000 });
  await openExportMenu(restored);
  await restored.getByTestId("export-html").click();
  const download = await downloadStarted;
  expect(download.suggestedFilename()).toBe("nodetrust-apple-inc-finding.html");
  const path = await download.path();
  const report = await readFile(path, "utf8");

  expect(report).toContain("Evidence-backed export");
  expect(report).toContain("Apple Inc.");
  expect(report).toMatch(/Citations \([1-9]\d*\)/);
  expect(report).toContain("Retained span");
  expect(report).toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/);
  expect(report).not.toMatch(/<script/i);
  await expect(restored.getByTestId("export-note")).toContainText(/Report exported with \d+ citations/);

  await restored.close();
});
