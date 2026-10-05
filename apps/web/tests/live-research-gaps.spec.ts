import { readFileSync } from "node:fs";
import { expect, test } from "playwright/test";

// Reads real research/preparation results. It does not seed data or approve database writes.
test("real missing-information research resolves gaps with reviewable primary evidence", async ({ page }) => {
  const manifest = process.env.NODETRUST_GAP_ACCEPTANCE_MANIFEST;
  test.skip(!manifest, "Requires real follow-up research and independently prepared previews");
  const examples = JSON.parse(readFileSync(manifest!, "utf8")) as Array<{ run: string; names: string[]; domain: string; minChanges: number }>;
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  for (const example of examples) {
    await test.step(example.domain, async () => {
      await page.goto(`/research?run=${example.run}`);
      const progress = page.getByRole("region", { name: "Follow-up research progress" });
      await expect(progress).toContainText("new supporting passages");
      await expect(progress).not.toContainText("No stronger evidence was found");
      const result = page.locator(".research-answer");
      for (const name of example.names) await expect(result).toContainText(name);
      await expect(result.locator(`a[href*="${example.domain}"]`).first()).toBeVisible();
      await expect(page.getByRole("heading", { name: "Database change preview" })).toBeVisible();
      const changes = page.getByRole("region", { name: "Database changes", exact: true });
      await expect(changes.getByRole("button", { name: "Confirm database changes" })).toBeEnabled();
      expect(await changes.locator("tbody tr").count()).toBeGreaterThanOrEqual(example.minChanges);
      await expect(page.getByRole("alert")).toHaveCount(0);
      await page.reload();
      await expect(page.getByRole("heading", { name: "Database change preview" })).toBeVisible();
      await expect(progress.getByRole("link", { name: "Open original proposal" })).toBeVisible();
    });
  }
  expect(errors).toEqual([]);
});
