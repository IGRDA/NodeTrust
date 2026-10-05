import { useState } from "react";

import { askQuestion, type QueryAskResult } from "../api/client";

export function AskPage() {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<QueryAskResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const prompt = question.trim();
    if (!prompt) {
      return;
    }
    setIsLoading(true);
    setError(null);
    try {
      setAnswer(await askQuestion(prompt, new Date().toISOString()));
    } catch (failure: unknown) {
      setAnswer(null);
      setError(failure instanceof Error ? failure.message : "Unable to answer question");
    } finally {
      setIsLoading(false);
    }
  };
  // ASK serves `follow_up`; `follow_ups` never existed.
  const followUps = answer?.follow_up ?? [];

  return (
    <main className="shell">
      <nav className="topbar" aria-label="Primary"><a className="brand" href="/">NODETRUST</a><span>Grounded ASK</span></nav>
      <header className="profile-header"><div><p className="eyebrow">Accepted knowledge only</p><h1>Ask the company brain</h1></div></header>
      <form className="panel form-panel" onSubmit={(event) => void submit(event)}>
        <label htmlFor="ask-question">Question</label>
        <textarea id="ask-question" value={question} onChange={(event) => setQuestion(event.target.value)} required rows={4} />
        <button className="primary-button" type="submit" disabled={isLoading}>{isLoading ? "Asking…" : "Ask"}</button>
      </form>
      {error === null ? null : <p className="error" role="alert">{error}</p>}
      {answer?.outcome === "answered" ? (
        <section className="ask-results" aria-label="Grounded answer">
          {answer.assertions.map((assertion) => (
            <article className="panel fact-card" data-testid="ask-answer" key={assertion.text}>
              <h2>{assertion.text}</h2>
              <p className="entity-id">
                {/* ASK serves `fact_ids` and `citations`; an assertion may rest on several. */}
                {assertion.fact_ids.map((factId: string) => <code key={factId}>{factId}</code>)}
              </p>
            </article>
          ))}
          {/* A citation is a full chain: its source and retained span live inside it, and it
              is optional on an abstention. */}
          {(answer.citations ?? []).map((citation) => (
            <article className="path-citation" data-testid="ask-citation" key={citation.citation_chain_id}>
              <strong>{citation.sources[0]?.name ?? "Unnamed source"}</strong>
              <p>{citation.evidence_spans[0]?.quoted_text ?? ""}</p>
              <small>As of {citation.as_of}</small>
            </article>
          ))}
        </section>
      ) : null}
      {answer?.outcome === "abstain" ? (
        <section className="panel unknown" data-testid="ask-abstention">
          <span className="unknown-pill">Abstained</span>
          <div><h2>No supported answer</h2><p>The retained graph does not support an assertion for this question.</p>
            <h3>Missing knowledge</h3><ul>{(answer.missing_knowledge ?? []).map((item: string) => <li data-testid="ask-missing-knowledge" key={item}>{item}</li>)}</ul>
            <h3>Follow-up</h3><ul>{followUps.map((item: string) => <li data-testid="ask-follow-up" key={item}>{item}</li>)}</ul>
          </div>
        </section>
      ) : null}
    </main>
  );
}
