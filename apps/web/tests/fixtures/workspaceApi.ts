import type { Page } from "playwright/test";
import { EVIDENCE, neighborhoodFor, propertiesFor, searchFor } from "./workspace";

/** Test-only transport. Production has no switch or access to this corpus. */
export async function workspaceApi(page: Page) {
  await page.route("**/api/v1/**", async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace("/api/v1", "");
    let body: unknown;
    if (path === "/search") body = searchFor(url.searchParams.get("q") ?? "");
    else if (path.startsWith("/neighborhood/")) body = neighborhoodFor(path.split("/").pop()!, Number(url.searchParams.get("depth")) === 2 ? 2 : 1);
    else if (path.endsWith("/properties")) body = propertiesFor(path.split("/")[2]!);
    else if (path.includes("/evidence/")) body = EVIDENCE[path.split("/").pop()!] ?? { evidence_id: path.split("/").pop(), quoted_text: "Retained test span", source_url: "https://example.invalid/source", source_kind: "Test fixture" };
    else if (path === "/country-risk-policy") body = { revision: 1, ratings: [{ country_code: "CN", level: "yellow", reason: "User policy" }, { country_code: "RU", level: "red", reason: "User policy" }, { country_code: "CU", level: "red", reason: "User policy" }] };
    else if (path.endsWith("/intelligence")) body = { entity_ref: path.split("/")[2], policy_revision: 1, signals: [], path_depth: 2, coverage_notice: "Test coverage" };
    else return route.fulfill({ status: 404, json: { detail: "No test fixture" } });
    return route.fulfill({ json: body });
  });
}
