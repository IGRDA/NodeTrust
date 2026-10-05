import { expect, test } from "playwright/test";

/**
 * T046 — against the real API, no mocked routes. `ScreenPage.tsx`'s CSV parser used to split
 * naively on newlines, so a quoted name carrying an embedded comma or a literal line break
 * silently corrupted into extra, truncated rows before it ever reached the API. This proves the
 * uploaded portfolio survives the round trip intact by inspecting the real outgoing request.
 */

test.beforeEach(async ({ page }) => {
  await page.goto("/screen");
});

test("a quoted name with an embedded comma is preserved as one portfolio row", async ({
  page,
}) => {
  const csv = 'name\n"Acme, Incorporated"\nBeta Holdings\n';
  await page.getByLabel("Portfolio upload").setInputFiles({
    name: "portfolio.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(csv),
  });

  const screenRequest = page.waitForRequest(
    (request) => request.method() === "POST" && request.url().includes("/screen"),
  );
  await page.getByRole("button", { name: "Screen portfolio" }).click();
  const request = await screenRequest;

  const body = request.postDataJSON() as { entity_refs: readonly string[] };
  expect(body.entity_refs).toEqual(["Acme, Incorporated", "Beta Holdings"]);
});

test("a quoted name spanning an embedded newline is preserved as one row, not two", async ({
  page,
}) => {
  const csv = 'name\n"Multi\nLine Holdings"\nSingle Line Co\n';
  await page.getByLabel("Portfolio upload").setInputFiles({
    name: "portfolio.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(csv),
  });

  const screenRequest = page.waitForRequest(
    (request) => request.method() === "POST" && request.url().includes("/screen"),
  );
  await page.getByRole("button", { name: "Screen portfolio" }).click();
  const request = await screenRequest;

  const body = request.postDataJSON() as { entity_refs: readonly string[] };
  expect(body.entity_refs).toEqual(["Multi\nLine Holdings", "Single Line Co"]);
});
