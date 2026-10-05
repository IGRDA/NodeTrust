import { workspaceApi } from "./fixtures/workspaceApi";
import { expect, test, type Page } from "playwright/test";
import { openExportMenu } from "./fixtures/popovers";

/**
 * Canvas filters — unmocked, against the real API and the seeded corpus.
 *
 * The property under test is that filtering is a *view* operation: it narrows what is drawn
 * without refetching and without touching the working set, and it says out loud how much it is
 * hiding, so a filtered canvas can never be mistaken for a complete one.
 */

async function place(page: Page, term: string, click = term) {
  await page.getByLabel("Search companies, people and addresses").fill(term);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.locator(`.rail-result:has-text("${click}")`).first().waitFor();
  await page.locator(`.rail-result:has-text("${click}")`).first().click();
  await page
    .locator("li", { has: page.locator(`.rail-result:has-text("${click}")`) })
    .first()
    .locator(".rail-add")
    .click();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/);
}

async function drawn(page: Page): Promise<{ nodes: number; edges: number }> {
  const text = (await page.locator(".canvas-bar").textContent()) ?? "";
  return {
    nodes: Number(/(\d+) node/.exec(text)?.[1] ?? 0),
    edges: Number(/(\d+) relationship/.exec(text)?.[1] ?? 0),
  };
}

/** What cytoscape actually put on the canvas, not what the bar claims. */
async function rendered(page: Page): Promise<{ nodes: number; edges: number }> {
  return page.evaluate(() => {
    const holder = document.querySelector<HTMLElement>('[data-testid="graph-canvas"]');
    const core = (holder as unknown as { _cyreg?: { cy: { nodes(): { length: number }; edges(): { length: number } } } })
      ?._cyreg?.cy;
    if (core === undefined) return { nodes: -1, edges: -1 };
    return { nodes: core.nodes().length, edges: core.edges().length };
  });
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());
  await page.reload();
});

test("the filter bar offers the kinds and DOM-002 categories actually on the canvas", async ({
  page,
}) => {
  await expect(page.getByTestId("canvas-filters")).toBeVisible();
  await expect(page.getByText("nothing placed yet")).toBeVisible();

  await place(page, "Apple Inc.");
  const kinds = await page.locator(".filter-row").first().locator(".filter-chip").allTextContents();
  expect(kinds.length).toBeGreaterThan(1);
  const allowedKinds = [
    "Company", "Person", "Address", "RegistrationId", "Jurisdiction", "CompanyGroup",
    "BankAccount", "PhoneNumber", "RiskTopic",
  ];
  for (const chip of kinds) {
    expect(allowedKinds.some((kind) => chip.startsWith(kind))).toBe(true);
  }

  const categories = await page
    .locator(".filter-row")
    .nth(1)
    .locator(".filter-chip")
    .allTextContents();
  expect(categories.length).toBeGreaterThan(0);
  const allowedCategories = [
    "Parents", "Ownership, Control & Organizational Structure", "Leadership & Management",
    "Facilitation & Support", "Business Associates", "Financial Relationships",
    "Contact Information", "Activities", "Transactions",
  ];
  for (const chip of categories) {
    expect(allowedCategories.some((name) => chip.startsWith(name))).toBe(true);
  }
});

test("hiding a kind removes it from the drawn graph and says how much is hidden", async ({
  page,
}) => {
  await place(page, "Apple Inc.");
  const before = await drawn(page);
  expect(before.nodes).toBeGreaterThan(5);
  await expect(page.getByTestId("filter-hidden")).toHaveCount(0);

  const chip = page.locator('.filter-chip[data-filter="Person"]');
  const personCount = Number((await chip.locator(".filter-chip-count").textContent()) ?? "0");
  expect(personCount).toBeGreaterThan(0);
  await chip.click();

  await expect(chip).toHaveAttribute("aria-pressed", "false");
  const after = await drawn(page);
  expect(after.nodes).toBe(before.nodes - personCount);
  expect(after.edges).toBeLessThan(before.edges);

  // The count of what is hidden is stated, so the view never reads as complete.
  const warning = page.getByTestId("filter-hidden");
  await expect(warning).toBeVisible();
  await expect(warning).toContainText("Filtered view");
  await expect(warning).toContainText(`${before.nodes - after.nodes} nodes`);
  await expect(warning).toContainText(`${before.edges - after.edges} relationship`);

  // And cytoscape really drew fewer elements, rather than only the caption changing.
  const canvas = await rendered(page);
  expect(canvas.nodes).toBe(after.nodes);
  expect(canvas.edges).toBe(after.edges);
});

test("hiding a relationship category hides its edges but keeps the entities", async ({ page }) => {
  await place(page, "Apple Inc.");
  const before = await drawn(page);
  const chip = page.locator('.filter-chip[data-filter="Leadership & Management"]');
  const count = Number((await chip.locator(".filter-chip-count").textContent()) ?? "0");
  expect(count).toBeGreaterThan(0);
  await chip.click();

  const after = await drawn(page);
  // The category filter is about relationships: the entities stay where they are.
  expect(after.nodes).toBe(before.nodes);
  expect(after.edges).toBe(before.edges - count);
  await expect(page.getByTestId("filter-hidden")).toContainText(`${count} relationship`);
});

test("filtering never refetches and never mutates the working set", async ({ page }) => {
  await place(page, "Apple Inc.");
  const before = await drawn(page);

  const calls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/")) calls.push(request.url());
  });

  await page.locator('.filter-chip[data-filter="Person"]').click();
  await page.locator('.filter-chip[data-filter="Contact Information"]').click();
  await expect(page.getByTestId("filter-hidden")).toBeVisible();
  await page.waitForTimeout(600);
  expect(calls).toEqual([]);

  // Clearing restores exactly the canvas that was there: nothing was thrown away.
  await page.getByTestId("filter-clear").click();
  await expect(page.getByTestId("filter-hidden")).toHaveCount(0);
  expect(await drawn(page)).toEqual(before);
  expect(calls).toEqual([]);

  // And the untouched working set is what an export sees, filters or not.
  await page.locator('.filter-chip[data-filter="Person"]').click();
  const download = await (async () => {
    const wait = page.waitForEvent("download", { timeout: 30000 });
    await openExportMenu(page);
    await page.getByTestId("export-csv").click();
    return wait;
  })();
  expect(download.suggestedFilename()).toContain("relationships.csv");
});

test("hiding everything says the entities are still in the investigation", async ({ page }) => {
  await place(page, "Apple Inc.");
  const chips = page.locator(".filter-row").first().locator(".filter-chip");
  const total = await chips.count();
  for (let index = 0; index < total; index += 1) {
    await chips.nth(index).click();
  }
  await expect(page.getByTestId("canvas-filtered-empty")).toBeVisible();
  await expect(page.getByTestId("canvas-filtered-empty")).toContainText(
    "Nothing has been removed from the investigation",
  );
  await expect(page.getByTestId("filter-hidden")).toBeVisible();

  await page.getByTestId("filter-clear").click();
  await expect(page.getByTestId("canvas-filtered-empty")).toHaveCount(0);
});

test("filters apply to a dense fixture through the live API transport", async ({ page }) => {
  await workspaceApi(page);
  await page.reload();
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
  await place(page, "uralmet", "Uralmet");

  const before = await drawn(page);
  const chip = page.locator('.filter-chip[data-filter="Person"]');
  await chip.click();
  const after = await drawn(page);
  expect(after.nodes).toBeLessThan(before.nodes);
  await expect(page.getByTestId("filter-hidden")).toBeVisible();
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
});
