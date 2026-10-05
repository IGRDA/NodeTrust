import { expect, test, type Page } from "playwright/test";

const baseUrl = process.env.NODETRUST_WEB_BASE_URL ?? "http://127.0.0.1:5173";

async function routeScreeningApi(page: Page): Promise<void> {
  await page.route("**/api/v1/watch-targets", async (route) => {
    if (route.request().method() === "POST") {
      await route.fulfill({ json: { target_id: "watch-1", status: "registered" } });
      return;
    }
    await route.fulfill({ json: [] });
  });
  await page.route("**/api/v1/screens", async (route) => {
    await route.fulfill({
      json: {
        rows: [
          {
            input: "Acme Holdings Ltd",
            normalized_input: "acme holdings ltd",
            outcome: "resolved",
            priority: "high",
            evidence: [{ citation: "Registry filing, 2026-09-01" }],
            ambiguities: [],
            coverage: { sources_checked: ["Companies House"], unresolved: [] },
          },
          {
            input: "Acme Ltd",
            normalized_input: "acme ltd",
            outcome: "unresolved",
            priority: "unknown",
            evidence: [],
            ambiguities: ["Two entities match this name"],
            coverage: { sources_checked: ["Companies House"], unresolved: ["identity"] },
          },
        ],
      },
    });
  });
}

test("watch targets and uploaded portfolios retain screening evidence, ambiguity, and coverage", async ({
  page,
}) => {
  await routeScreeningApi(page);

  await page.goto(`${baseUrl}/watch-targets`);
  await page.getByLabel("Watch target").fill("Acme Holdings Ltd");
  await page.getByRole("button", { name: "Register watch target" }).click();
  await expect(page.getByTestId("watch-target-status")).toContainText("registered");

  await page.goto(`${baseUrl}/screen`);
  await page.getByLabel("Portfolio upload").setInputFiles({
    name: "portfolio.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("name\nAcme Holdings Ltd\nAcme Ltd\n"),
  });
  await page.getByRole("button", { name: "Screen portfolio" }).click();

  const resolved = page.getByTestId("screen-row-acme-holdings-ltd");
  await expect(resolved).toContainText("high");
  await expect(resolved).toContainText("Registry filing, 2026-09-01");
  await expect(resolved).toContainText("Companies House");

  const unresolved = page.getByTestId("screen-row-acme-ltd");
  await expect(unresolved).toContainText("unknown");
  await expect(unresolved).toContainText("Two entities match this name");
  await expect(unresolved).toContainText("identity");
});
