import { expect, test } from "playwright/test";

/** BEH-042 — unmocked, against the seeded corpus. */

async function place(page: import("playwright/test").Page, term: string) {
  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill(term);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator(`.rail-result:has-text("${term}")`).first().click();
  await page.locator(".rail-add").first().click();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/);
  await page.getByRole("tab", { name: /Connections/ }).click();
  await expect(page.locator(".connection-group").first()).toBeVisible();
}

test("every drawn relationship carries a readable registry label", async ({ page }) => {
  await place(page, "Apple Inc.");
  // The label vocabulary is served by the API from the CTR-003 registry (ADR-0064). The
  // inspector renders the same labels the canvas draws.
  const labels = await page.locator(".connection-line .predicate").allTextContents();
  expect(labels.length).toBeGreaterThan(0);
  for (const label of labels) {
    expect(label).not.toMatch(/_/); // a predicate id leaking through
    expect(label.replace(/[→←]\s*/, "").trim().length).toBeGreaterThan(2);
  }
  expect(labels.join(" ")).toMatch(/Director of|Officer of|Registered at|Direct parent of/);
});

test("connections are grouped under the DOM-002 taxonomy", async ({ page }) => {
  await place(page, "Apple Inc.");
  const categories = await page.locator(".connection-group summary").allTextContents();
  expect(categories.length).toBeGreaterThan(0);
  const allowed = [
    "Parents", "Ownership, Control & Organizational Structure", "Leadership & Management",
    "Facilitation & Support", "Business Associates", "Financial Relationships",
    "Contact Information", "Activities", "Transactions",
  ];
  for (const category of categories) {
    expect(allowed.some((name) => category.startsWith(name))).toBe(true);
  }
});

test("an unknown ownership share reads as unknown, never as 0%", async ({ page }) => {
  await place(page, "Apple Inc.");
  const unknown = page.locator(".connection-meta .unknown").first();
  await expect(unknown).toBeVisible();
  await expect(unknown).toHaveAttribute("title", /.+/);
  // No connection anywhere may render a missing share as zero.
  await expect(page.locator(".connection-meta").filter({ hasText: "0%" })).toHaveCount(0);
  await expect(page.locator(".connection-meta .unknown")).not.toHaveCount(0);
});

test("selecting an edge opens the evidence drawer on a retained span", async ({ page }) => {
  await place(page, "Apple Inc.");
  await page.locator(".connection-meta .evidence-link").first().click();
  const drawer = page.getByRole("dialog", { name: "Evidence for graph edge" });
  await expect(drawer).toBeVisible({ timeout: 5000 });
  // A drawer with an empty span is not evidence.
  await expect(drawer.locator("mark")).not.toBeEmpty();
});

test("adding a neighbour merges it in without duplicating what is already drawn", async ({ page }) => {
  await place(page, "Apple Inc.");
  const count = async () =>
    Number(/(\d+) node/.exec((await page.locator(".canvas-bar").textContent()) ?? "")?.[1] ?? 0);
  const before = await count();
  expect(before).toBeGreaterThan(0);

  await page.locator(".connection-neighbour").first().click();
  await page.waitForTimeout(800);
  const after = await count();
  expect(after).toBeGreaterThanOrEqual(before);

  // Adding the very same neighbour again must not grow the canvas.
  await page.locator(".connection-neighbour").first().click();
  await page.waitForTimeout(800);
  expect(await count()).toBe(after);
});
