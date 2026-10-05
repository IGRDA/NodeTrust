import { expect, test } from "playwright/test";

/**
 * T044 — against the real API, no mocked routes. A submitted research request only ever
 * starts as `queued`; nothing in this dev profile runs the worker roles that would carry it
 * to a terminal state (that needs the full compose topology — see
 * specs/006-local-release-candidate/EDD.md §4.3), so this only asserts what is actually
 * reachable here: the workspace captures the `run_id` `POST /research` returns and polls it,
 * visibly, rather than submitting and forgetting.
 */

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
});

test("submitting an unmatched name is visibly tracked, not fire-and-forget", async ({ page }) => {
  const name = `Unmatched Research Target ${Date.now()}`;
  await page.getByLabel("Search companies, people and addresses").fill(name);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByTestId("no-match")).toBeVisible();

  const researchRequest = page.waitForResponse(
    (response) => response.request().method() === "POST" && response.url().includes("/research"),
  );
  await page.getByRole("button", { name: `Research this name` }).click();
  const submitted = await researchRequest;
  expect(submitted.ok()).toBe(true);

  await expect(page.locator(".research-status")).toBeVisible();
  const badge = page.getByTestId("research-status");
  await expect(badge).toBeVisible();
  await expect(badge).toHaveAttribute("aria-busy", "true");
  await expect(badge).toContainText("…");

  // The workspace must actually poll the run it was handed, not just display "queued" once.
  await page.waitForRequest((request) => /\/runs\//.test(request.url()));
});
