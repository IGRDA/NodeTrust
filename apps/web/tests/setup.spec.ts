import { expect, test } from "playwright/test";

// This suite targets a disposable, freshly installed stack, with no request mocks.
test.skip(process.env.NODETRUST_SETUP_TEST !== "1", "requires an isolated setup installation");
test.use({ video: "on" });

test("fresh deployment serves each page and real JSON through the gateway", async ({ page, request }) => {
  const errors: string[] = [];
  const serverErrors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("response", (response) => {
    if (response.status() >= 500) serverErrors.push(`${response.status()} ${response.url()}`);
  });
  for (const path of ["/", "/queries", "/research", "/brain", "/evaluations", "/data-health", "/settings/sources"]) {
    const response = await page.goto(path);
    expect(response?.ok()).toBe(true);
    await expect(page.getByRole("navigation", { name: "Main navigation" })).toBeVisible();
    await page.waitForLoadState("networkidle");
    await expect(page.locator("body")).not.toContainText(/JSON.parse|Unexpected token/);
  }
  for (const path of ["/health", "/api/v1/workbench/config", "/api/v1/country-risk-policy", "/api/v1/workbench/runs"]) {
    const response = await request.get(path);
    expect(response.ok(), path).toBe(true);
    expect(response.headers()["content-type"]).toContain("application/json");
    await response.json();
  }
  const icon = await request.get("/favicon.svg");
  expect(icon.ok()).toBe(true);
  expect(icon.headers()["content-type"]).toContain("image/svg+xml");
  expect(errors).toEqual([]);
  expect(serverErrors).toEqual([]);
});

test("empty installation reports unavailable research capabilities honestly", async ({ request }) => {
  const response = await request.get("/api/v1/workbench/config");
  expect(response.ok()).toBe(true);
  const config = await response.json();
  expect(config.worker_ready).toBe(false);
  expect(config.ingestion_ready).toBe(false);
  const runs = await request.get("/api/v1/workbench/runs");
  expect(runs.ok()).toBe(true);
  expect(await runs.json()).toEqual([]);
});
