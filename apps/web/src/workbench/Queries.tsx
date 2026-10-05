import { useEffect, useState } from "react";
import type {
  ConsoleQuery,
  ConsoleResult,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import { QueryGraph } from "./QueryGraph";
import { executeQuery, request } from "./client";
import { PageBar } from "../shell/PageBar";

export function Queries() {
  const [language, setLanguage] = useState<ConsoleQuery["language"]>("sql");
  const [query, setQuery] = useState(
    "SELECT * FROM api_entity_search LIMIT 25",
  );
  const [question, setQuestion] = useState("");
  const [schema, setSchema] = useState<Record<string, string[]>>({});
  const [result, setResult] = useState<ConsoleResult | null>(null);
  const [history, setHistory] = useState<
    { language: ConsoleQuery["language"]; query: string }[]
  >(() => {
    try {
      return JSON.parse(localStorage.getItem("nodetrust:queries") ?? "[]");
    } catch {
      return [];
    }
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    request<{ sql: Record<string, string[]> }>("/schema")
      .then((value) => setSchema(value.sql))
      .catch((cause) => setError(cause.message));
  }, []);
  async function run() {
    setBusy(true);
    setError("");
    try {
      setResult(await executeQuery({ language, query, limit: 100 }));
      const next = [
        { language, query },
        ...history.filter((item) => item.query !== query),
      ].slice(0, 20);
      setHistory(next);
      localStorage.setItem("nodetrust:queries", JSON.stringify(next));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function draft() {
    setBusy(true);
    setError("");
    try {
      const value = await request<ConsoleQuery>("/query/draft", {
        question,
        language,
        model_id: "codex",
      });
      setQuery(value.query);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="workbench-screen">
      <PageBar section="Investigate" title="Queries">
        <span className="pill">Read-only</span>
      </PageBar>
      <div className="screen-scroll">
        <div className="screen-body">
          <div className="screen-intro">
            <div>
              <h1>Query your knowledge</h1>
              <p>
                Explore the relational record and its graph projection from one
                workspace.
              </p>
            </div>
          </div>
          {error && (
            <p className="notice error" role="alert">
              {error}
            </p>
          )}
          <div className="query-layout">
            <aside className="panel schema-browser">
              <h2>Schema</h2>
              {Object.entries(schema).map(([table, columns]) => (
                <details key={table}>
                  <summary>{table}</summary>
                  <ul>
                    {columns.map((column) => (
                      <li key={column}>
                        <code>{column}</code>
                      </li>
                    ))}
                  </ul>
                </details>
              ))}
              {Object.keys(schema).length === 0 && (
                <p className="muted">Schema requires a database connection.</p>
              )}
              <h2>Recent queries</h2>
              {history.map((item, index) => (
                <button
                  className="history-item"
                  key={index}
                  onClick={() => {
                    setLanguage(item.language);
                    setQuery(item.query);
                    setResult(null);
                  }}
                >
                  {item.language.toUpperCase()} · {item.query.slice(0, 55)}
                </button>
              ))}
            </aside>
            <section>
              <div className="panel">
                <div className="segmented" role="group" aria-label="Query language">
                  <button
                    className={language === "sql" ? "active" : ""}
                    onClick={() => {
                      setLanguage("sql");
                      setQuery("SELECT * FROM api_entity_search LIMIT 25");
                      setResult(null);
                    }}
                  >
                    PostgreSQL · SQL
                  </button>
                  <button
                    className={language === "cypher" ? "active" : ""}
                    onClick={() => {
                      setLanguage("cypher");
                      setQuery("MATCH (a)-[r]->(b) RETURN a, r, b LIMIT 25");
                      setResult(null);
                    }}
                  >
                    Knowledge graph · Cypher
                  </button>
                </div>
                <label className="question-draft">
                  Ask in plain English
                  <div className="inline-form">
                    <input
                      value={question}
                      onChange={(e) => setQuestion(e.target.value)}
                      placeholder="Which companies share the same address?"
                    />
                    <button
                      disabled={!question.trim() || busy}
                      onClick={() => void draft()}
                    >
                      Draft query
                    </button>
                  </div>
                </label>
                <label>
                  Review query
                  <textarea
                    className="code-editor"
                    rows={10}
                    spellCheck={false}
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                  />
                </label>
                <div className="action-row">
                  <span className="muted">
                    Raw queries use the time filters you write. Up to 100 rows · 5
                    second timeout.
                  </span>
                  <button
                    className="primary"
                    disabled={busy || !query.trim()}
                    onClick={() => void run()}
                  >
                    {busy ? "Working…" : "Run query"}
                  </button>
                </div>
              </div>
              <section className="panel query-results">
                <div className="section-heading">
                  <h2>Results</h2>
                  {result && (
                    <span>
                      {result.rows.length} rows · {result.elapsed_ms} ms ·{" "}
                      {result.store}
                    </span>
                  )}
                </div>
                {result ? (
                  <>
                    {result.store.startsWith("Neo4j") && (
                      <QueryGraph rows={result.rows} />
                    )}
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            {result.columns.map((column) => (
                              <th key={column}>{column}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {result.rows.map((row, index) => (
                            <tr key={index}>
                              {result.columns.map((column) => (
                                <td key={column}>
                                  {typeof row[column] === "object"
                                    ? JSON.stringify(row[column])
                                    : String(row[column] ?? "—")}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    {result.truncated && (
                      <p className="notice">
                        Results truncated. Narrow the query to inspect additional
                        records.
                      </p>
                    )}
                  </>
                ) : (
                  <div className="empty-state">
                    <h3>Explore with a question</h3>
                    <p>Draft or write a query, inspect it, and run it here.</p>
                  </div>
                )}
              </section>
            </section>
          </div>
        </div>
      </div>
    </main>
  );
}
