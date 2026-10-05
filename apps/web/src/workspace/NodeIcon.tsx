import type { CSSProperties } from "react";

/** Local, matching SVGs work offline and in exported reports. */
const paths: Readonly<Record<string, string>> = {
  Company: "M4 21V3h12v18M16 9h4v12M8 7h4M8 11h4M8 15h4M8 21v-3h4v3",
  Person: "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21v-2a8 8 0 0 1 16 0v2",
  Address: "M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0M15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  BankAccount: "M2 8l10-6 10 6H2M4 10v9m5-9v9m6-9v9m5-9v9M2 22h20",
  PhoneNumber: "M6 3h4l1 5-3 2a15 15 0 0 0 6 6l2-3 5 1v4a3 3 0 0 1-3 3C9 20 4 15 3 6a3 3 0 0 1 3-3",
  RegistrationId: "M3 4h18v16H3V4M7 8h4M7 12h10M7 16h7",
  Jurisdiction: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M3 12h18M12 3c5 6 5 12 0 18-5-6-5-12 0-18",
  CompanyGroup: "M9 2h6v6H9V2M2 16h6v6H2v-6m14 0h6v6h-6v-6M12 8v4M5 16v-4h14v4",
  RiskTopic: "M12 2l9 4v6c0 5-9 10-9 10S3 17 3 12V6l9-4M12 7v6m0 3v1",
};
export function nodeIconSvg(kind: string, color = "#334155"): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="${color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[kind] ?? paths.RegistrationId}"/></svg>`;
}
export function nodeIconUrl(kind: string, color?: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(nodeIconSvg(kind, color))}`;
}
export function NodeIcon({ kind }: { kind: string }) {
  // A mask rather than an <img> so the glyph takes the surrounding text colour throughout the app.
  return (
    <span
      className="node-icon"
      aria-hidden="true"
      style={{ "--icon": `url("${nodeIconUrl(kind, "#000")}")` } as CSSProperties}
    />
  );
}
