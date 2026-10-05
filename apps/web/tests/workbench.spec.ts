import { expect, test } from "playwright/test";

test("SQL console reads the database and rejects writes", async ({ page }) => {
  await page.goto("/queries");
  await page
    .getByLabel("Review query")
    .fill("SELECT COUNT(*) AS entity_aliases FROM api_entity_search");
  await page.getByRole("button", { name: "Run query", exact: true }).click();
  await expect(page.locator(".query-results")).toContainText("PostgreSQL");
  await expect(page.locator(".query-results tbody tr")).toHaveCount(1);
  await page.getByLabel("Review query").fill("DELETE FROM entities");
  await page.getByRole("button", { name: "Run query", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("read-only");
});

test("research source modes and strategy limits are configurable", async ({
  page,
}) => {
  await page.goto("/research");
  await expect(
    page.getByRole("heading", { name: "Research studio" }),
  ).toBeVisible();
  await page.getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: "Web search", exact: true }).click();
  await expect(page.getByLabel("Source URLs · one per line")).toHaveCount(0);
  await page.getByRole("group", { name: "Sources", exact: true }).getByRole("button", { name: "URLs + web", exact: true }).click();
  await expect(page.getByLabel("Source URLs · one per line")).toBeVisible();
  await page.getByRole("group", { name: "Strategy", exact: true }).getByRole("button", { name: "Deep", exact: true }).click();
  await page.getByText("Models & budget", { exact: true }).click();
  await expect(page.getByLabel("Time limit (seconds)")).toHaveValue("1200");
  await expect(page.getByLabel("Document limit")).toHaveValue("80");
  await expect(
    page.getByText("Preview keeps accepted knowledge unchanged.", {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("combobox", { name: "Output", exact: true }),
  ).toHaveCount(0);
});

test("data health exposes live database availability", async ({ page }) => {
  await page.goto("/data-health");
  await expect(
    page.getByRole("heading", { name: "Data health" }),
  ).toBeVisible();
  await expect(page.locator(".health-grid")).toContainText("PostgreSQL");
  await expect(page.locator(".health-grid")).toContainText("Ready");
});

test("connections can be selected and added from the right inspector", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByLabel("Search companies, people and addresses")
    .fill("Apple Inc.");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator('.rail-result:has-text("Apple Inc.")').first().click();
  await page.getByRole("tab", { name: /Connections/ }).click();
  const selection = page
    .locator('.inspector input[type="checkbox"]:not(:disabled)')
    .first();
  await selection.check();
  await page
    .getByRole("button", { name: "Add selected (1)", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Already on graph", exact: true }).first(),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Add selected (0)", exact: true }),
  ).toBeDisabled();
});
