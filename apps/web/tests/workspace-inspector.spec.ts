import { workspaceApi } from "./fixtures/workspaceApi";
import { expect, test } from "playwright/test";

/** T045 — the inspector, unmocked, against the seeded corpus. */

async function inspect(page: import("playwright/test").Page, term: string) {
  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill(term);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator(`.rail-result:has-text("${term}")`).first().click();
  await expect(page.locator(".inspector-header h2")).toContainText(term);
}

test("the header names the entity, its kind and its jurisdiction", async ({ page }) => {
  await inspect(page, "Apple Inc.");
  await expect(page.locator(".inspector-header .eyebrow")).toHaveText("Company");
  await expect(page.locator(".inspector-sub")).toContainText("US");
});

test("Properties lists aliases by type, each with reachable evidence", async ({ page }) => {
  await inspect(page, "Apple Inc.");
  await expect(page.locator(".property")).not.toHaveCount(0);
  // FR-114: a displayed value with no evidence reference cannot be served, so every row has one.
  const rows = await page.locator(".property").count();
  expect(await page.locator(".property .evidence-link").count()).toBe(rows);
  await expect(page.locator(".properties")).toContainText("Apple Computer, Inc.");
});

test("Citations name the sources behind the entity", async ({ page }) => {
  await inspect(page, "Apple Inc.");
  await page.getByRole("tab", { name: "Sources" }).click();
  await expect(page.locator(".citations li")).not.toHaveCount(0);
  await expect(page.locator(".citation-source").first()).not.toBeEmpty();
});

test("History shows the belief timeline with its status", async ({ page }) => {
  await inspect(page, "Apple Inc.");
  await page.getByRole("tab", { name: "History" }).click();
  await expect(page.locator(".history li")).not.toHaveCount(0);
  await expect(page.locator(".history .status").first()).toHaveText(/accepted|superseded|retired/);
});

test("a person inspects to their Leadership & Management connections", async ({ page }) => {
  await inspect(page, "LEVINSON ARTHUR D");
  await expect(page.locator(".inspector-header .eyebrow")).toHaveText("Person");
  await page.getByRole("tab", { name: /Connections/ }).click();
  await expect(page.locator(".connection-group summary")).toContainText("Leadership & Management");
  await expect(page.locator(".connection-neighbour").first()).toContainText(/Apple/i);
});

test("an unresolved candidate is visually distinct from an accepted finding", async ({ page }) => {
  // Isolated transport fixture exercises a namesake without adding it to real data.
  await workspaceApi(page);
  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill("banco");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.locator(".flag.candidate").first()).toBeVisible();
  await expect(page.locator(".flag.designated")).toHaveCount(0);
});
