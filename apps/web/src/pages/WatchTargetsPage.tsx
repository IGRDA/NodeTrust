import { useState } from "react";

import { registerWatchTarget } from "../api/client";

export function WatchTargetsPage() {
  const [target, setTarget] = useState("");
  const [status, setStatus] = useState<string | null>(null);

  const register = async () => {
    try {
      const result = await registerWatchTarget(target);
      setStatus(result.status);
    } catch (error: unknown) {
      setStatus(error instanceof Error ? error.message : "Unable to register target");
    }
  };
  return (
    <main className="shell">
      <nav className="topbar" aria-label="Primary"><a className="brand" href="/">NODETRUST</a><span>Watch targets</span></nav>
      <header className="profile-header"><div><p className="eyebrow">Research planning</p><h1>Watch targets</h1></div></header>
      <section className="panel form-panel">
        <label htmlFor="watch-target">Watch target</label>
        <input id="watch-target" value={target} onChange={(event) => setTarget(event.target.value)} />
        <button className="primary-button" type="button" onClick={() => void register()} disabled={!target.trim()}>
          Register watch target
        </button>
        {status === null ? null : <p data-testid="watch-target-status">{status}</p>}
      </section>
    </main>
  );
}
