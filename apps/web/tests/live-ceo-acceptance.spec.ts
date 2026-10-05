import { readFileSync } from "node:fs";
import { expect, test } from "playwright/test";

// Read-only verification of real, explicitly confirmed runs; never seed the application.
test("confirmed CEO research survives reload and exposes both entities and source evidence", async ({ page }) => {
  const manifest = process.env.NODETRUST_CEO_ACCEPTANCE_MANIFEST;
  test.skip(!manifest, "Requires the manifest of real, confirmed research runs");
  test.setTimeout(120_000);
  page.setDefaultTimeout(10_000);
  const cases = JSON.parse(readFileSync(manifest!, "utf8")) as Array<{
    company: string; person: string; run: string; domain: string;
  }>;
  expect(cases).toHaveLength(4);
  const pageErrors: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  for (const example of cases) {
    await test.step(example.company, async () => {
      await page.goto(`/research?run=${example.run}`);
      await expect(page.getByRole("region", { name: "Database changes", exact: true })).toContainText("PostgreSQL: committed");
      await page.reload();
      await expect(page.getByRole("region", { name: "Database changes", exact: true })).toContainText("PostgreSQL: committed");
      for (const [name, kind, neighbour] of [[example.company, "Company", example.person], [example.person, "Person", example.company]]) {
        await page.goto("/");
        await page.getByRole("textbox", { name: "Search companies, people and addresses", exact: true }).fill(name);
        await page.getByRole("button", { name: "Search", exact: true }).click();
        await page.locator(".rail-result").filter({ hasText: name }).first().click();
        await expect(page.locator(".inspector-header h2")).toHaveText(name);
        await expect(page.locator(".inspector-header .eyebrow")).toHaveText(kind);
        await expect(page.locator(".inspector-sub")).toContainText("candidate");
        await page.getByRole("tab", { name: /Connections/ }).click();
        await expect(page.locator(".connection-neighbour").filter({ hasText: neighbour })).toBeVisible();
        await expect(page.locator(".inspector")).toContainText(/Chief Executive Officer|chief executive officer|CEO/);
        await page.locator(".inspector .evidence-link").first().click();
        const evidence = page.getByRole("dialog");
        await expect(evidence).toContainText(example.domain);
        await expect(evidence).toContainText(example.person);
        await expect(evidence.getByRole("alert")).toHaveCount(0);
        await page.getByRole("button", { name: "Close evidence", exact: true }).click();
      }
    });
  }
  expect(pageErrors).toEqual([]);
});
