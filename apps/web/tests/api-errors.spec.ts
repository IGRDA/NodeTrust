import { expect, test } from "playwright/test";

for (const path of ["/research", "/brain", "/evaluations", "/data-health", "/settings/sources"]) {
  test(`${path} explains an HTML gateway response without a JSON parser crash`, async ({ page }) => {
    const crashes: string[] = [];
    page.on("pageerror", error => crashes.push(error.message));
    await page.route("**/api/v1/workbench/**", route => route.fulfill({
      status: 200, contentType: "text/html", body: "<!doctype html><html>App shell</html>",
    }));
    await page.goto(path);
    await expect(page.getByRole("alert").first()).toContainText("web app is connected");
    await expect(page.getByRole("alert").first()).not.toContainText(/JSON.parse|Unexpected token/);
    expect(crashes).toEqual([]);
  });
}

test("invalid JSON and structured API errors remain actionable", async ({ page }) => {
  await page.route("**/api/v1/workbench/**", route => route.fulfill({
    status: 200, contentType: "application/json", body: "{broken",
  }));
  await page.goto("/research");
  await expect(page.getByRole("alert")).toContainText("API returned invalid JSON");
  await page.unroute("**/api/v1/workbench/**");
  await page.route("**/api/v1/workbench/**", route => route.fulfill({
    status: 503, json: { detail: "Research worker is offline" },
  }));
  await page.reload();
  await expect(page.getByRole("alert")).toHaveText("Research worker is offline");
});

test("query submission handles a gateway response without parsing HTML", async ({ page }) => {
  await page.route("**/api/v1/workbench/**", route => route.fulfill({
    status: 502, contentType: "text/html", body: "<h1>Bad gateway</h1>",
  }));
  await page.goto("/queries");
  await page.getByLabel("Review query").fill("SELECT COUNT(*) FROM api_entity_search");
  await page.getByRole("button", { name: "Run query", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("HTTP 502");
});
