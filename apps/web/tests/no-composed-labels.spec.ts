import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test } from "playwright/test";

/**
 * INV-106 / ADR-0064 — a fitness test, not a browser test.
 *
 * Relationship labels are data in the CTR-003 registry, served by the API. A client that
 * transforms a predicate id into a human string reintroduces exactly the drift the registry
 * exists to prevent: rename a predicate in a migration and the UI silently starts claiming
 * something else, with no test failing.
 *
 * This is deliberately a source scan. There is no runtime state in which a browser could
 * observe the difference between a served label and a well-prettified id, which is what
 * makes the failure mode invisible without a check like this one.
 */

const SOURCE_ROOT = fileURLToPath(new URL("../src", import.meta.url));

/** Composing a displayed string from a predicate id, in the forms we have actually seen. */
const FORBIDDEN: readonly { readonly pattern: RegExp; readonly why: string }[] = [
  {
    pattern: /\bpredicate\b[^;\n]*\.replaceAll?\s*\(/,
    why: "prettifying a predicate id with replace/replaceAll",
  },
  {
    pattern: /\bpredicate\b[^;\n]*\.split\s*\(\s*["'`]_["'`]\s*\)/,
    why: "splitting a predicate id on underscores to build words",
  },
  {
    pattern: /\bpredicate\b[^;\n]*\.toLowerCase\s*\(\s*\)[^;\n]*\b(join|map|charAt)\b/,
    why: "title-casing a predicate id",
  },
];

function sourceFiles(directory: string): string[] {
  return readdirSync(directory).flatMap((entry) => {
    const path = join(directory, entry);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(ts|tsx)$/.test(path) ? [path] : [];
  });
}

test("INV-106: no browser source composes a relationship label from a predicate id", () => {
  const offences: string[] = [];

  for (const path of sourceFiles(SOURCE_ROOT)) {
    const contents = readFileSync(path, "utf8");
    contents.split("\n").forEach((line, index) => {
      // A demo fixture may legitimately contain the word `predicate` in data position.
      if (line.trimStart().startsWith("//")) return;
      for (const { pattern, why } of FORBIDDEN) {
        if (pattern.test(line)) {
          offences.push(`${path}:${index + 1} — ${why}\n    ${line.trim()}`);
        }
      }
    });
  }

  expect(
    offences,
    `Relationship labels come from the CTR-003 registry via the API (ADR-0064).\n` +
      `Use edge.predicate_label / connection.predicate_label instead:\n\n${offences.join("\n")}`,
  ).toEqual([]);
});
