import { expect, test, type Page } from "playwright/test";

const baseUrl = process.env.NODETRUST_WEB_BASE_URL ?? "http://127.0.0.1:5173";

async function openAsk(page: Page, question: string): Promise<void> {
  await page.goto(`${baseUrl}/ask`);
  await page.getByLabel("Question").fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
}

test("ASK displays each material assertion with citation and audit provenance", async ({ page }) => {
  await page.route("**/api/v1/ask", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({
      question: "Who owns Target Co?",
      as_of: expect.any(String),
    });
    await route.fulfill({
      json: {
        outcome: "answered",
        assertions: [
          {
            text: "Acme Holdings owns 60% of Target Co.",
            fact_id: "fact-accepted",
            citation_chain_id: "citation-chain-1",
          },
        ],
        citations: [
          {
            citation_chain_id: "citation-chain-1",
            assertion: "Acme Holdings owns 60% of Target Co.",
            source_name: "National Registry",
            quoted_text: "Acme Holdings holds sixty percent of Target Co.",
            as_of: "2026-09-09",
          },
        ],
        audit: [
          {
            fact_id: "fact-accepted",
            citation_chain_id: "citation-chain-1",
            evidence_id: "evidence-1",
            recorded_at: "2026-09-09T12:00:00Z",
          },
        ],
      },
    });
  });

  await openAsk(page, "Who owns Target Co?");

  await expect(page.getByTestId("ask-answer")).toContainText(
    "Acme Holdings owns 60% of Target Co.",
  );
  await expect(page.getByTestId("ask-citation")).toContainText("National Registry");
  await expect(page.getByTestId("ask-citation")).toContainText(
    "Acme Holdings holds sixty percent of Target Co.",
  );
  await expect(page.getByTestId("ask-audit")).toContainText("fact-accepted");
  await expect(page.getByTestId("ask-audit")).toContainText("evidence-1");
  await expect(page.getByTestId("ask-abstention")).toHaveCount(0);
});

test("ASK visibly abstains with missing knowledge and a bounded follow-up", async ({ page }) => {
  await page.route("**/api/v1/ask", async (route) => {
    expect(route.request().method()).toBe("POST");
    await route.fulfill({
      json: {
        outcome: "abstain",
        assertions: [],
        citations: [],
        audit: [],
        missing_knowledge: ["No accepted ownership fact is valid at the requested time."],
        follow_ups: ["Check the official registry for Target Co. ownership after 2026-09-01."],
      },
    });
  });

  await openAsk(page, "Who owns Target Co?");

  await expect(page.getByTestId("ask-abstention")).toBeVisible();
  await expect(page.getByTestId("ask-answer")).toHaveCount(0);
  await expect(page.getByTestId("ask-citation")).toHaveCount(0);
  await expect(page.getByTestId("ask-audit")).toHaveCount(0);
  await expect(page.getByTestId("ask-missing-knowledge")).toContainText(
    "No accepted ownership fact is valid at the requested time.",
  );
  await expect(page.getByTestId("ask-follow-up")).toContainText(
    "Check the official registry for Target Co. ownership after 2026-09-01.",
  );
});
