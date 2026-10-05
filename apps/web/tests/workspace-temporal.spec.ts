import { expect, test } from "playwright/test";

/**
 * DOM-003 through the browser, unmocked.
 *
 * The API refuses to default either clock, so the workspace has to state both on every read.
 * These tests exist because the failure mode is silent: drop the parameters and every request
 * 422s, or — worse — add a server-side default and the UI starts answering a different question
 * than the one the analyst asked.
 */

test("every workspace read states both clocks", async ({ page }) => {
  const reads: URL[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    // The shell's worker-status check (`/workbench/config`) is operational metadata with no
    // temporal contract; every knowledge read is still held to both clocks.
    if (
      url.pathname.startsWith("/api/v1/") &&
      !url.pathname.includes("/evidence/") &&
      !url.pathname.startsWith("/api/v1/workbench/")
    ) {
      reads.push(url);
    }
  });

  await page.goto("/");
  await page.getByLabel("Search companies, people and addresses").fill("apple");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator(".rail-add").first().click();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/);
  await page.locator(".rail-result").first().click();
  await expect(page.locator(".inspector-header h2")).not.toBeEmpty();

  expect(reads.length).toBeGreaterThan(2);
  for (const url of reads) {
    const world = url.searchParams.get("world_as_of");
    const belief = url.searchParams.get("belief_as_of");
    expect(world, `${url.pathname} omitted world_as_of`).not.toBeNull();
    expect(belief, `${url.pathname} omitted belief_as_of`).not.toBeNull();
    // Both must be real instants, not empty strings the server would reject.
    expect(Number.isNaN(Date.parse(world ?? ""))).toBe(false);
    expect(Number.isNaN(Date.parse(belief ?? ""))).toBe(false);
  }
});

test("the API refuses a read that names only one clock", async ({ request }) => {
  const now = new Date().toISOString();
  const both = await request.get(
    `/api/v1/search?q=apple&world_as_of=${now}&belief_as_of=${now}`,
  );
  const worldOnly = await request.get(`/api/v1/search?q=apple&world_as_of=${now}`);
  const beliefOnly = await request.get(`/api/v1/search?q=apple&belief_as_of=${now}`);
  const neither = await request.get("/api/v1/search?q=apple");

  expect(both.status()).toBe(200);
  expect([worldOnly.status(), beliefOnly.status(), neither.status()]).toEqual([422, 422, 422]);
});

test("a belief time before the corpus existed reports that we knew nothing", async ({ request }) => {
  const now = new Date().toISOString();
  const today = await request.get(
    `/api/v1/search?q=apple&world_as_of=${now}&belief_as_of=${now}`,
  );
  const before = await request.get(
    `/api/v1/search?q=apple&world_as_of=${now}&belief_as_of=2020-01-01T00:00:00Z`,
  );

  expect((await today.json()).outcome).toBe("matched");
  // Not an error and not an empty page of results: an explicit "we knew nothing then".
  expect(before.status()).toBe(200);
  expect((await before.json()).outcome).toBe("no_match");
});
