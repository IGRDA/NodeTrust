import { readFile } from "node:fs/promises";

import { expect, test, type Download, type Page } from "playwright/test";
import { openExportMenu } from "./fixtures/popovers";

/**
 * Export — unmocked, against the real API and the seeded corpus.
 *
 * The export is the product's claim in file form: every relationship row must carry the
 * evidence id of the retained span it rests on, and an unknown ownership share must read as
 * "unknown" with its reason rather than as 0% (SC-106). Mocking the API here would let the
 * exporter agree with a fixture instead of with the contract, which is the failure this whole
 * vertical is meant to avoid.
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

async function text(download: Download): Promise<string> {
  const path = await download.path();
  return readFile(path, "utf8");
}

async function grab(page: Page, testId: string): Promise<Download> {
  const wait = page.waitForEvent("download", { timeout: 30000 });
  await openExportMenu(page);
  await page.getByTestId(testId).click();
  return wait;
}

/** A minimal RFC-4180 reader: the export quotes every cell, so this is enough to parse it. */
function parseCsv(body: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  const source = body.replace(/^﻿/, "");
  for (let index = 0; index < source.length; index += 1) {
    const character = source[index];
    if (quoted) {
      if (character === '"' && source[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else if (character === '"') quoted = false;
      else cell += character;
      continue;
    }
    if (character === '"') quoted = true;
    else if (character === ",") {
      row.push(cell);
      cell = "";
    } else if (character === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else if (character !== "\r") cell += character;
  }
  if (cell !== "" || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }
  return rows;
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => window.localStorage.clear());
  await page.reload();
});

test("nothing can be exported from an empty canvas", async ({ page }) => {
  await expect(page.getByTestId("export-csv")).toBeDisabled();
  await expect(page.getByTestId("export-html")).toBeDisabled();
});

test("the CSV carries one row per relationship, each with its evidence id", async ({ page }) => {
  await place(page, "Apple Inc.");
  const download = await grab(page, "export-csv");
  expect(download.suggestedFilename()).toMatch(/^nodetrust-apple-inc-relationships\.csv$/);

  const body = await text(download);
  expect(body.startsWith("﻿")).toBe(true); // UTF-8 for non-Latin labels
  const rows = parseCsv(body);

  // Row 0 states the provenance of the file itself; row 1 is the header.
  expect(rows[0]?.[0]).toContain("Evidence-backed export");
  expect(rows[1]).toEqual([
    "subject_label",
    "predicate_label",
    "object_label",
    "percentage",
    "percentage_unknown_reason",
    "valid_from",
    "source_name",
    "evidence_id",
    "details",
  ]);

  const data = rows.slice(2);
  expect(data.length).toBeGreaterThan(3);
  const drawn = Number(
    /(\d+) relationship/.exec((await page.locator(".canvas-bar").textContent()) ?? "")?.[1] ?? 0,
  );
  expect(data.length).toBe(drawn);

  for (const row of data) {
    expect(row).toHaveLength(9);
    // Provenance is the point: a row without an evidence reference is not a finding.
    expect(row[7]).toMatch(/^[0-9a-f-]{36}$/);
    expect(row[0]?.length).toBeGreaterThan(0);
    expect(row[2]?.length).toBeGreaterThan(0);
    // INV-106: the served registry label, never a prettified predicate id.
    expect(row[1]).not.toMatch(/_/);
    expect((row[1] ?? "").length).toBeGreaterThan(2);
    // The source is named from the API, never invented.
    expect(row[6]?.length).toBeGreaterThan(0);
  }
  expect(data.map((row) => row[1]).join(" ")).toMatch(/Director of|Officer of|Registered at/);
});

test("SC-106: an unknown share is exported as unknown with its reason, never as 0%", async ({
  page,
}) => {
  await place(page, "Apple Inc.");
  const rows = parseCsv(await text(await grab(page, "export-csv"))).slice(2);

  expect(rows.some((row) => row[3] === "unknown" || row[3] === "not applicable")).toBe(true);
  for (const row of rows) {
    expect(row[3]).not.toBe("0%");
    expect(row[3]).not.toBe("0");
    expect(row[3]).not.toBe("");
    if (row[3] === "unknown" || row[3] === "not applicable") {
      // The reason travels with the cell, so a reader is never left to guess.
      expect((row[4] ?? "").length).toBeGreaterThan(10);
    }
  }
});

test("the printable report lists properties, categories and every citation", async ({ page }) => {
  await place(page, "Apple Inc.");
  const download = await grab(page, "export-html");
  expect(download.suggestedFilename()).toBe("nodetrust-apple-inc-finding.html");
  const body = await text(download);

  // Self-contained: no network reference of any kind for the renderer to fetch.
  expect(body).not.toMatch(/<script/i);
  expect(body).not.toMatch(/<link[^>]+rel=["']?stylesheet/i);
  expect(body).toContain("@media print");
  expect(body).toContain("Evidence-backed export");
  expect(body).toContain("Apple Inc.");
  expect(body).toContain("<h2>Properties</h2>");
  expect(body).toContain("Connections by category");
  expect(body).toContain("Citations (");

  // Grouped under the DOM-002 taxonomy the API serves, not a client-side guess.
  expect(body).toMatch(/Leadership &amp; Management|Contact Information|Ownership, Control/);
  // Every citation row is an evidence id with a resolved source.
  const ids = [...body.matchAll(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g)];
  expect(ids.length).toBeGreaterThan(5);
  expect(body).toContain("Retained span");
  // A missing share is never written as a zero one. (`100%` legitimately ends in `0%`, so the
  // check is anchored to a whole cell rather than to a substring.)
  expect(body).not.toMatch(/>\s*0%\s*</);
  // CTR-038 connections now carry `carries_share`, so a relationship that has no ownership
  // share reads "not applicable" rather than "unknown" — the same fact used to read one way in
  // the inspector and the other on the canvas. Either wording satisfies SC-106; what matters is
  // that a missing share is stated, never zeroed.
  expect(body).toMatch(/>(unknown|not applicable)</);

  // The report renders as a real document, not just as a string.
  const view = await page.context().newPage();
  await view.setContent(body);
  await expect(view.locator("h1")).toContainText("Apple Inc.");
  await expect(view.getByTestId("export-notice")).toBeVisible();
  await expect(view.locator("table")).not.toHaveCount(0);
  await view.close();
});

test("exports have no synthetic-data mode or switch", async ({ page }) => {
  await expect(page.getByTestId("demo-toggle")).toHaveCount(0);
  await expect(page.getByTestId("export-demo-marker")).toHaveCount(0);
});

test("the object URL behind a download is revoked once the file is handed over", async ({
  page,
}) => {
  await place(page, "Apple Inc.");
  await page.evaluate(() => {
    const store = { created: 0, revoked: 0 };
    (window as unknown as { __urls: typeof store }).__urls = store;
    const create = URL.createObjectURL.bind(URL);
    const revoke = URL.revokeObjectURL.bind(URL);
    URL.createObjectURL = (blob: Blob) => {
      store.created += 1;
      return create(blob);
    };
    URL.revokeObjectURL = (url: string) => {
      store.revoked += 1;
      revoke(url);
    };
  });

  await grab(page, "export-csv");
  await expect
    .poll(async () =>
      page.evaluate(() => (window as unknown as { __urls: { revoked: number } }).__urls.revoked),
    )
    .toBeGreaterThan(0);
  const counts = await page.evaluate(
    () => (window as unknown as { __urls: { created: number; revoked: number } }).__urls,
  );
  expect(counts.revoked).toBe(counts.created);
});

test("a non-Latin label survives the round trip into the CSV", async ({ page }) => {
  await place(page, "汇丰", "汇丰");
  const rows = parseCsv(await text(await grab(page, "export-csv")));
  const joined = rows.map((row) => row.join(" ")).join("\n");
  expect(joined).toContain("汇丰");
});
