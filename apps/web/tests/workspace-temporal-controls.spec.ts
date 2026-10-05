import { expect, test } from "playwright/test";
import { openTemporalControls } from "./fixtures/popovers";

/**
 * T045 — against the real API, no mocked routes. Both clocks always default to now
 * (`workspace-temporal.spec.ts` already proves that); this proves an analyst can actually move
 * them, and that moving one re-issues the in-flight search with the new value rather than
 * leaving the canvas holding a read from a clock nobody asked for anymore.
 */

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
});

test("the temporal controls are always visible", async ({
  page,
}) => {
  await expect(page.getByTestId("temporal-controls")).toBeVisible();

  await page.reload();
  await expect(page.getByTestId("temporal-controls")).toBeVisible();
});

test("moving the world clock re-issues the search with the new world_as_of", async ({ page }) => {
  await page.getByLabel("Search companies, people and addresses").fill("apple");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.locator('.rail-group[data-kind="Company"]')).toBeVisible();

  const requested = page.waitForRequest(
    (request) => request.method() === "GET" && request.url().includes("/api/v1/search"),
  );
  // A local `datetime-local` value with no timezone suffix; asserting the browser's own
  // interpretation of it (rather than a literal date string) keeps this independent of the
  // runner's timezone.
  await openTemporalControls(page);
  await page.getByTestId("world-as-of").fill("2020-01-01T00:00");
  const request = await requested;

  const url = new URL(request.url());
  const worldAsOf = url.searchParams.get("world_as_of");
  expect(worldAsOf).not.toBeNull();
  // The browser interprets the timezone-less input in its own local zone, so the UTC instant
  // can land on either side of midnight; a wide, timezone-tolerant window still proves the
  // request moved to the requested date rather than staying at "now".
  const millisFromTarget = Math.abs(
    new Date(worldAsOf ?? "").getTime() - new Date("2020-01-01T00:00:00Z").getTime(),
  );
  expect(millisFromTarget).toBeLessThan(24 * 60 * 60 * 1000);
});

test("Reset to now resets both clocks together", async ({ page }) => {
  await openTemporalControls(page);
  await page.getByTestId("world-as-of").fill("2020-01-01T00:00");
  await page.getByTestId("belief-as-of").fill("2021-06-15T00:00");
  await page.getByTestId("temporal-reset").click();

  const worldValue = await page.getByTestId("world-as-of").inputValue();
  const beliefValue = await page.getByTestId("belief-as-of").inputValue();
  const currentYear = new Date().getUTCFullYear().toString();
  expect(worldValue.startsWith(currentYear)).toBe(true);
  expect(beliefValue.startsWith(currentYear)).toBe(true);
});
