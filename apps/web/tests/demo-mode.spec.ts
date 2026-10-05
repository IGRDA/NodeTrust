import { expect, test } from "playwright/test";

test("old demo preferences cannot enable synthetic data", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("nodetrust.workspace.mode", "demo"));
  await page.goto("/");
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
  await expect(page.getByTestId("demo-banner")).toHaveCount(0);
  await expect(page).toHaveTitle("NodeTrust");
  await expect(page.getByTestId("canvas-empty")).toBeVisible();
  await expect(page.getByTestId("temporal-controls")).toBeVisible();
});

test("API failure never replaces real results with a sample", async ({ page }) => {
  await page.route("**/api/v1/search?**", route => route.fulfill({ status: 503, json: { detail: "Unavailable" } }));
  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill("uralmet");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.locator(".rail-result")).toHaveCount(0);
  await expect(page.locator(".rail-status.error")).toBeVisible();
});

test("evaluations expose recorded runs without synthetic dataset controls", async ({ page }) => {
  await page.route("**/api/v1/workbench/config", route => route.fulfill({ json: { models: [], worker_ready: false, ingestion_ready: false, langfuse_url: "http://127.0.0.1:3000" } }));
  await page.route("**/api/v1/workbench/runs", route => route.fulfill({ json: [] }));
  await page.route("**/api/v1/workbench/evaluations", route => route.fulfill({ json: { results: [] } }));
  await page.goto("/evaluations");
  await expect(page.getByRole("heading", { name: "Evaluations", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /synthetic|demo|sample/i })).toHaveCount(0);
  await expect(page.getByText("Complete an investigation to compare its results here.")).toBeVisible();
});
