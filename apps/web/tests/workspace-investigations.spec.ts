import { expect, test, type Page } from "playwright/test";

/**
 * Saved investigations — unmocked, against the real API and the seeded corpus.
 *
 * `route.fulfill` is deliberately absent from this file. A saved investigation stores only
 * entity refs and re-fetches everything else, so a mocked run would exercise the mock's idea of
 * the neighbourhood endpoint rather than the API's, which is precisely the drift these specs
 * exist to catch.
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

async function nodeCount(page: Page): Promise<number> {
  const text = (await page.locator(".canvas-bar").textContent()) ?? "";
  return Number(/(\d+) node/.exec(text)?.[1] ?? 0);
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());
  await page.reload();
});

test("a named investigation survives the tab that made it", async ({ page }) => {
  await place(page, "Apple Inc.");
  const before = await nodeCount(page);
  expect(before).toBeGreaterThan(1);

  await page.getByTestId("investigation-name").fill("Apple officers");
  await page.getByTestId("investigation-save").click();
  await expect(page.getByTestId("investigation-note")).toContainText("Apple officers");

  // A new page object is a new tab: nothing survives but what was written down.
  const second = await page.context().newPage();
  await second.goto("/");
  await second.getByTestId("investigation-list-toggle").click();
  await expect(second.getByTestId("investigation-item")).toHaveCount(1);
  await expect(second.getByTestId("investigation-item")).toContainText("Apple officers");
  await expect(second.getByTestId("canvas-empty")).toBeVisible();

  await second.getByTestId("investigation-open").click();
  await expect(second.locator(".canvas-bar")).toContainText(`${before} nodes`, { timeout: 20000 });
  await expect(second.getByTestId("canvas-empty")).toHaveCount(0);
  await second.close();
});

test("a restore re-fetches through the data source rather than replaying a stored payload", async ({
  page,
}) => {
  await place(page, "Apple Inc.");
  await page.getByTestId("investigation-name").fill("Refetch check");
  await page.getByTestId("investigation-save").click();
  await expect(page.getByTestId("investigation-note")).toBeVisible();

  // What is on disk is refs, a name and a mode — no labels, no percentages, no evidence ids.
  const stored = await page.evaluate(() =>
    window.localStorage.getItem("nodetrust.workspace.investigations"),
  );
  expect(stored).not.toBeNull();
  const parsed = JSON.parse(stored ?? "{}") as {
    investigations: {
      name: string;
      mode: string;
      node_refs: string[];
      selected_ref: string | null;
    }[];
  };
  expect(parsed.investigations).toHaveLength(1);
  const record = parsed.investigations[0];
  expect(record?.mode).toBe("live");
  expect(record?.node_refs.length).toBeGreaterThan(1);
  expect(JSON.stringify(record)).not.toContain("Apple Inc.");
  expect(JSON.stringify(record)).not.toContain("predicate");

  // The reopened canvas nonetheless carries live labels, which can only have come from the API.
  const requests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/neighborhood/")) requests.push(request.url());
  });
  await page.reload();
  await page.getByTestId("investigation-list-toggle").click();
  await page.getByTestId("investigation-open").click();
  await expect(page.locator(".canvas-bar")).toContainText(/[1-9]\d* nodes?/, { timeout: 20000 });
  expect(requests.length).toBeGreaterThan(0);
  await expect(page.getByTestId("canvas-filters").getByRole("button", { name: /^Company/ })).toBeVisible();
});

test("legacy synthetic investigations cannot be restored as real entities", async ({ page }) => {
  await page.evaluate(() => localStorage.setItem("nodetrust.workspace.investigations", JSON.stringify({schema: 2, investigations: [{ id: "old-demo", name: "Synthetic bookmark", mode: "demo", node_refs: ["e0000000-0000-4000-8000-000000000001"], selected_ref: null, filters: {}, world_at: "", belief_at: "", citation_chain_ids: [], saved_at: "2026-09-01T00:00:00Z" }]})));
  const requested: string[] = [];
  page.on("request", r => { if (r.url().includes("e0000000")) requested.push(r.url()); });
  await page.reload();
  await page.getByTestId("investigation-list-toggle").click();
  await expect(page.getByTestId("investigation-item")).toHaveCount(0);
  expect(requested).toEqual([]);
});

test("investigations can be listed, reopened and deleted", async ({ page }) => {
  await place(page, "Apple Inc.");
  await page.getByTestId("investigation-name").fill("First");
  await page.getByTestId("investigation-save").click();
  await page.getByTestId("investigation-name").fill("Second");
  await page.getByTestId("investigation-save").click();

  await page.getByTestId("investigation-list-toggle").click();
  await expect(page.getByTestId("investigation-item")).toHaveCount(2);

  await page
    .getByTestId("investigation-item")
    .filter({ hasText: "First" })
    .getByTestId("investigation-delete")
    .click();
  await expect(page.getByTestId("investigation-item")).toHaveCount(1);
  await expect(page.getByTestId("investigation-item")).toContainText("Second");

  await page.reload();
  await page.getByTestId("investigation-list-toggle").click();
  await expect(page.getByTestId("investigation-item")).toHaveCount(1);
});

test("saving the same name twice overwrites rather than accumulating duplicates", async ({
  page,
}) => {
  await place(page, "Apple Inc.");
  await page.getByTestId("investigation-name").fill("Working set");
  await page.getByTestId("investigation-save").click();
  await page.getByTestId("investigation-name").fill("working SET");
  await page.getByTestId("investigation-save").click();

  await page.getByTestId("investigation-list-toggle").click();
  await expect(page.getByTestId("investigation-item")).toHaveCount(1);
});

test("a browser with site data blocked still gets a working workspace", async ({ page }) => {
  // Every storage access throws, the way a locked-down browser behaves — not merely empty.
  await page.addInitScript(() => {
    const boom = () => {
      throw new Error("site data is blocked");
    };
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      get: () => ({ getItem: boom, setItem: boom, removeItem: boom, clear: boom }),
    });
  });
  await page.goto("/");

  // The workspace is fully usable: search, place, inspect.
  await place(page, "Apple Inc.");
  await page.getByRole("tab", { name: /Connections/ }).click();
  await expect(page.locator(".connection-group").first()).toBeVisible();

  // Saving says plainly that it did not happen instead of pretending.
  await expect(page.getByTestId("investigation-save")).toBeDisabled();
  await expect(page.getByText(/not storing site data/)).toBeVisible();
});

test("an empty canvas cannot be saved as an investigation", async ({ page }) => {
  await page.getByTestId("investigation-name").fill("Nothing here");
  await page.getByTestId("investigation-save").click();
  await expect(page.getByTestId("investigation-note")).toContainText(
    "nothing on the canvas to save",
  );
  await page.getByTestId("investigation-list-toggle").click();
  await expect(page.getByTestId("investigation-item")).toHaveCount(0);
});
