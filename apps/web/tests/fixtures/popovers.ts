import type { Page } from "playwright/test";

/**
 * The Explore toolbar keeps its clocks and exports in `<details>` popovers. Opening is
 * idempotent: clicking the summary of an already-open popover would close it again.
 */
async function open(page: Page, container: string, toggle: string): Promise<void> {
  const isOpen = await page
    .getByTestId(container)
    .evaluate((element) => (element as HTMLDetailsElement).open);
  if (!isOpen) await page.getByTestId(toggle).click();
}

export const openTemporalControls = (page: Page) =>
  open(page, "temporal-controls", "temporal-toggle");

export const openExportMenu = (page: Page) => open(page, "export-controls", "export-toggle");
