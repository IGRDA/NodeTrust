import { expect, test, type Page } from "playwright/test";

const entityId = "target-entity";
const sourceId = "risk-source";
const asOf = "2026-09-09";
const baseUrl = process.env.NODETRUST_WEB_BASE_URL ?? "http://127.0.0.1:5173";

function profileFixture(exposureSummary: Record<string, unknown>): Record<string, unknown> {
  return {
    entity_id: entityId,
    name: "Target Entity",
    relationships: [],
    exposure_summary: exposureSummary,
  };
}

async function routeProfile(
  page: Page,
  exposureSummary: Record<string, unknown>,
): Promise<void> {
  await page.route(`**/v1/profile/${entityId}`, async (route) => {
    await route.fulfill({ json: profileFixture(exposureSummary) });
  });
}

test("PROFILE shows a determinate exposure as equal interval bounds", async ({ page }) => {
  await routeProfile(page, {
    topic: "RISK-TOPIC",
    source_entity_ref: sourceId,
    lower: 0.6,
    upper: 0.6,
    status: "determinate",
    unknown_segments: [],
  });

  await page.goto(`${baseUrl}/profile/${entityId}`);

  await expect(page.getByTestId("profile-exposure-summary")).toContainText("RISK-TOPIC");
  await expect(page.getByTestId("exposure-lower")).toHaveText("60%");
  await expect(page.getByTestId("exposure-upper")).toHaveText("60%");
});

test("PROFILE keeps an unknown segment visibly indeterminate instead of collapsing it to zero", async ({
  page,
}) => {
  await routeProfile(page, {
    topic: "RISK-TOPIC",
    source_entity_ref: sourceId,
    lower: 0,
    upper: 0.6,
    status: "indeterminate",
    reason: "missing_bounds",
    unknown_segments: [
      {
        from_entity_id: "holdco",
        to_entity_id: entityId,
        reason: "not_disclosed",
      },
    ],
  });

  await page.goto(`${baseUrl}/profile/${entityId}`);

  await expect(page.getByTestId("profile-exposure-summary")).toContainText("Indeterminate");
  await expect(page.getByTestId("exposure-lower")).toHaveText("0%");
  await expect(page.getByTestId("exposure-upper")).toHaveText("60%");
  await expect(page.getByTestId("exposure-unknown")).toContainText("not disclosed");
  await expect(page.getByTestId("profile-exposure-summary")).not.toHaveText(/^0%$/);
});

test("opening a PROFILE exposure renders its path graph, weakest hop, and citations", async ({
  page,
}) => {
  await routeProfile(page, {
    topic: "RISK-TOPIC",
    source_entity_ref: sourceId,
    lower: 0,
    upper: 0.6,
    status: "indeterminate",
    unknown_segments: [],
  });
  await page.route(/\/v1\/path\?.*/, async (route) => {
    await route.fulfill({
      json: {
        source_entity_ref: sourceId,
        target_entity_ref: entityId,
        as_of: asOf,
        status: "indeterminate",
        lower: 0,
        upper: 0.6,
        paths: [
          {
            edges: [
              { evidence_id: "evidence-source-holdco", from: sourceId, to: "holdco" },
              { evidence_id: "evidence-weakest", from: "holdco", to: entityId },
            ],
          },
        ],
        weakest_hop: "evidence-weakest",
        citations: [
          {
            evidence_id: "evidence-weakest",
            source_url: "https://registry.example.test/filing/1",
            quoted_text: "Holdco owns an undisclosed interest.",
          },
        ],
      },
    });
  });

  await page.goto(`${baseUrl}/profile/${entityId}`);
  await page.getByTestId("open-path").click();

  await expect(page).toHaveURL(new RegExp(`/path/${sourceId}/${entityId}`));
  await expect(page.getByTestId("path-graph")).toBeVisible();
  await expect(page.getByTestId("weakest-hop")).toContainText("evidence-weakest");
  await expect(page.getByTestId("path-citation")).toContainText(
    "Holdco owns an undisclosed interest.",
  );
});
