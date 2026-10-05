import { expect, test } from "playwright/test";

/**
 * BEH-041 — against the REAL API and the seeded corpus. No `route.fulfill` anywhere in this
 * file: `003`'s five specs were 100% mocked, which is exactly why the contract drift it
 * documented went unnoticed.
 */

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
});

async function search(page: import("playwright/test").Page, term: string) {
  await page.getByLabel("Search companies, people and addresses").fill(term);
  await page.getByRole("button", { name: "Search", exact: true }).click();
}

test("search results are grouped by CTR-001 kind with per-kind counts", async ({ page }) => {
  await search(page, "apple");
  const company = page.locator('.rail-group[data-kind="Company"]');
  await expect(company).toBeVisible();
  const count = await page.getByTestId("count-Company").textContent();
  expect(Number(count)).toBeGreaterThan(0);
  const rendered = await company.locator(".rail-result").count();
  expect(rendered).toBe(Number(count));
});

test("a surname search reaches a named person, with no UUID on the path", async ({ page }) => {
  await search(page, "levinson");
  const person = page.locator('.rail-group[data-kind="Person"] .rail-result').first();
  await expect(person).toBeVisible();
  await expect(person).toContainText(/levinson/i);
  await expect(person).not.toContainText(/[0-9a-f]{8}-[0-9a-f]{4}-/);
});

test("a former name is labelled as one, not silently shown as the legal name", async ({ page }) => {
  await search(page, "apple computer");
  await expect(page.locator(".alias-type").first()).toContainText(/former name|trade name/);
});

test("an unknown name is an explicit no-match, not a weak substitute", async ({ page }) => {
  await search(page, "zzzqqq-not-a-company-zzzqqq");
  await expect(page.getByTestId("no-match")).toBeVisible();
  await expect(page.getByTestId("no-match")).toContainText(/no entity was invented/i);
  await expect(page.locator(".rail-result")).toHaveCount(0);
});

test("adding a result places it on the canvas", async ({ page }) => {
  await search(page, "apple");
  await page.locator(".rail-add").first().click();
  await expect(page.getByTestId("graph-canvas").locator("canvas").first()).toBeVisible();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/);
});
