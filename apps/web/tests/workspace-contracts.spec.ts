import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test } from "playwright/test";

const testDirectory = path.dirname(fileURLToPath(import.meta.url));
const repositoryRoot = path.resolve(testDirectory, "../../..");
const clientPath = path.join(repositoryRoot, "apps/web/src/api/client.ts");
const investigationStorePath = path.join(
  repositoryRoot,
  "apps/web/src/workspace/investigationStore.ts",
);
const exporterPath = path.join(
  repositoryRoot,
  "apps/web/src/workspace/exporter.ts",
);
const generatedTypesModule =
  "../../../../packages/contracts-codegen/generated/typescript/index";

const operations = [
  {
    name: "PATH",
    endpoint: "/api/v1/path",
    requestType: "QueryPathRequest",
    resultType: "QueryPathResult",
    requestFields: [
      "document_type",
      "schema_version",
      "source_entity_ref",
      "target_entity_ref",
      "as_of",
      "temporal_view",
    ],
  },
  {
    name: "SCREEN",
    endpoint: "/api/v1/screen",
    requestType: "QueryScreenRequest",
    resultType: "QueryScreenResult",
    requestFields: [
      "document_type",
      "schema_version",
      "entity_refs",
      "as_of",
      "topics",
    ],
  },
  {
    name: "ASK",
    endpoint: "/api/v1/ask",
    requestType: "QueryAskRequest",
    resultType: "QueryAskResult",
    requestFields: [
      "document_type",
      "schema_version",
      "question",
      "as_of",
      "scope",
    ],
  },
] as const;

async function requiredSource(filePath: string, purpose: string): Promise<string> {
  expect(
    existsSync(filePath),
    `${purpose} must exist at ${path.relative(repositoryRoot, filePath)}`,
  ).toBe(true);
  return readFile(filePath, "utf8");
}

function importedNames(source: string, moduleName: string): Set<string> {
  const declarations = source.matchAll(
    /import\s+(?:type\s+)?\{([\s\S]*?)\}\s+from\s+["']([^"']+)["'];?/g,
  );
  for (const declaration of declarations) {
    if (declaration[2] !== moduleName) {
      continue;
    }
    return new Set(
      declaration[1]
        .split(",")
        .map((entry) => entry.trim().replace(/^type\s+/, "").split(/\s+as\s+/)[0])
        .filter(Boolean),
    );
  }
  return new Set();
}

function withoutImportsAndComments(source: string): string {
  return source
    .replace(/import[\s\S]*?from\s+["'][^"']+["'];?/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\/\/.*$/gm, "");
}

function occurrences(source: string, identifier: string): number {
  return source.match(new RegExp(`\\b${identifier}\\b`, "g"))?.length ?? 0;
}

test("PATH, SCREEN, and ASK use only their generated request and result contracts", async () => {
  const client = await requiredSource(clientPath, "the deployed API client");
  const generatedImports = importedNames(client, generatedTypesModule);
  const implementation = withoutImportsAndComments(client);

  for (const operation of operations) {
    expect(
      generatedImports,
      `${operation.name} must import ${operation.requestType} from generated contracts`,
    ).toContain(operation.requestType);
    expect(
      generatedImports,
      `${operation.name} must import ${operation.resultType} from generated contracts`,
    ).toContain(operation.resultType);

    expect(implementation).not.toMatch(
      new RegExp(`\\binterface\\s+${operation.requestType}\\b`),
    );
    expect(implementation).not.toMatch(
      new RegExp(`\\btype\\s+${operation.requestType}\\s*=`),
    );
    expect(implementation).not.toMatch(
      new RegExp(`\\binterface\\s+${operation.resultType}\\b`),
    );
    expect(implementation).not.toMatch(
      new RegExp(`\\btype\\s+${operation.resultType}\\s*=`),
    );

    expect(
      occurrences(implementation, operation.requestType),
      `${operation.name} must type its outbound value as ${operation.requestType}`,
    ).toBeGreaterThan(0);
    expect(
      occurrences(implementation, operation.resultType),
      `${operation.name} must type its inbound value as ${operation.resultType}`,
    ).toBeGreaterThan(0);
    expect(client).toContain(operation.endpoint);

    // The field list makes contract drift visible in this fitness test; the generated
    // request type remains the authority for value types and closed-object checking.
    for (const field of operation.requestFields) {
      expect(
        client,
        `${operation.name} wire contract must retain ${field}`,
      ).toContain(field);
    }
  }

  expect(implementation).not.toMatch(
    /\b(?:interface|type)\s+(?=\w*(?:Path|Screen|Ask))(?=\w*(?:Request|Result|Payload|Response))\w+\b/,
  );
});

test("investigation schema 3 persists every restorable analytical field", async () => {
  const store = withoutImportsAndComments(
    await requiredSource(investigationStorePath, "the investigation-v3 store"),
  );
  const retainedFields = [
    "node_refs",
    "selected_ref",
    "filters",
    "world_at",
    "belief_at",
    "citation_chain_ids",
    "policy_revision",
  ] as const;

  expect(store).toMatch(/\b(?:const\s+SCHEMA\s*=\s*3|schema\s*:\s*3)\b/);
  expect(store).toMatch(/\bschema\s*:\s*(?:SCHEMA|3)\b/);
  for (const field of retainedFields) {
    expect(
      occurrences(store, field),
      `investigation schema 3 must declare and persist ${field}`,
    ).toBeGreaterThanOrEqual(2);
  }
});

test("export consumes retained citation chains and visibly rejects an uncited save", async () => {
  const exporter = withoutImportsAndComments(
    await requiredSource(exporterPath, "the investigation-v3 exporter"),
  );

  expect(occurrences(exporter, "citation_chain_ids")).toBeGreaterThanOrEqual(2);
  expect(exporter).toMatch(
    /(?:citation_chain_ids\s*\.\s*length\s*===?\s*0|!\s*[^;\n]*citation_chain_ids\s*\.\s*length)/,
  );
  expect(exporter).toMatch(
    /(?:throw\s+new\s+Error|error\s*:)[\s\S]{0,240}["'`][^"'`]*citation[^"'`]*["'`]/i,
  );
});
