import { useState } from "react";

import { screenPortfolio, type ScreenRow } from "../api/client";
import { ScreeningRow } from "../components/ScreeningRow";

/**
 * T046. The naive `csv.split(/\r?\n/)` this replaced treated a quoted cell's embedded newline
 * as a row break and never unescaped a doubled quote, so `"Smith, John & Co."` or a name
 * spanning a quoted line break silently corrupted into extra, truncated rows. This is a
 * minimal RFC 4180 reader: quoted fields may contain commas, newlines and `""` for a literal
 * quote; only the first column is kept, since the portfolio upload is single-column (`name`).
 */
function parseCsvRows(csv: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let index = 0;
  const pushField = () => {
    row.push(field);
    field = "";
  };
  const pushRow = () => {
    pushField();
    rows.push(row);
    row = [];
  };
  while (index < csv.length) {
    const char = csv[index];
    if (inQuotes) {
      if (char === '"') {
        if (csv[index + 1] === '"') {
          field += '"';
          index += 2;
          continue;
        }
        inQuotes = false;
        index += 1;
        continue;
      }
      field += char;
      index += 1;
      continue;
    }
    if (char === '"') {
      inQuotes = true;
      index += 1;
      continue;
    }
    if (char === ",") {
      pushField();
      index += 1;
      continue;
    }
    if (char === "\r") {
      index += 1;
      continue;
    }
    if (char === "\n") {
      pushRow();
      index += 1;
      continue;
    }
    field += char;
    index += 1;
  }
  if (field !== "" || row.length > 0) {
    pushRow();
  }
  return rows;
}

function entries(csv: string): string[] {
  return parseCsvRows(csv)
    .slice(1)
    .map((row) => (row[0] ?? "").trim())
    .filter(Boolean);
}

export function ScreenPage() {
  const [items, setItems] = useState<string[]>([]);
  const [rows, setRows] = useState<readonly ScreenRow[]>([]);
  const [error, setError] = useState<string | null>(null);

  const upload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0];
    if (file !== undefined) {
      setItems(entries(await file.text()));
    }
  };
  const submit = async () => {
    try {
      setError(null);
      setRows((await screenPortfolio(items)).rows);
    } catch (failure: unknown) {
      setError(failure instanceof Error ? failure.message : "Unable to screen portfolio");
    }
  };
  return (
    <main className="shell">
      <nav className="topbar" aria-label="Primary"><a className="brand" href="/">NODETRUST</a><span>Portfolio screen</span></nav>
      <header className="profile-header"><div><p className="eyebrow">Evidence-backed triage</p><h1>Screen portfolio</h1></div></header>
      <section className="panel form-panel">
        <label htmlFor="portfolio-upload">Portfolio upload</label>
        <input accept=".csv,text/csv" id="portfolio-upload" type="file" onChange={(event) => void upload(event)} />
        <button className="primary-button" type="button" onClick={() => void submit()} disabled={items.length === 0}>Screen portfolio</button>
        {error === null ? null : <p className="error" role="alert">{error}</p>}
      </section>
      <section className="screening-results">{rows.map((row) => <ScreeningRow key={row.input} row={row} />)}</section>
    </main>
  );
}
