import { expect, test } from "playwright/test";

// Existing installs may still have the retired dark-mode preference saved.
test.use({ colorScheme: "dark" });
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("nodetrust.theme", "dark"));
});

for (const path of ["/", "/research", "/brain", "/queries", "/evaluations", "/data-health", "/settings/sources", "/ask", "/screen", "/watch-targets"]) {
  test(`${path} stays light with a saved dark preference and dark OS`, async ({ page }) => {
    await page.goto(path);
    const navigation = page.getByRole("navigation", { name: "Main navigation" });
    await expect(navigation).toBeVisible();
    await expect(navigation.getByRole("group", { name: "Theme" })).toHaveCount(0);
    await expect(navigation.getByRole("button", { name: /^(Light|Dark)$/ })).toHaveCount(0);
    await expect(page.locator("html")).toHaveCSS("color-scheme", "light");
    await expect(page.locator("body")).toHaveCSS("background-color", "rgb(246, 248, 251)");
    await expect(page.locator(".brand-symbol")).toHaveCSS("background-color", "rgb(65, 149, 255)");
    await expect(navigation).toHaveCSS("background-color", "rgb(255, 255, 255)");
    await page.emulateMedia({ colorScheme: "light" });
    await page.emulateMedia({ colorScheme: "dark" });
    await expect(page.locator("body")).toHaveCSS("background-color", "rgb(246, 248, 251)");
  });
}

test("the palette carries through navigation, query controls and legacy controls", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Explore", exact: true })).toHaveCSS("background-color", "rgb(227, 238, 255)");
  await page.getByRole("button", { name: /Search or jump to/ }).click();
  await page.getByRole("textbox", { name: "Search or jump to" }).fill("Queries");
  await page.getByRole("textbox", { name: "Search or jump to" }).press("Enter");
  await expect(page).toHaveURL(/\/queries$/);
  await expect(page.getByRole("button", { name: "Run query", exact: true })).toHaveCSS("background-color", "rgb(29, 89, 184)");
  await page.goto("/ask");
  await expect(page.locator(".primary-button")).toHaveCSS("background-color", "rgb(29, 89, 184)");
});
