# simulation

Time-gated replay of the real world, plus the synthetic world generator.

## Owns
- Replay corpus capture: dated releases, Wayback CDX snapshots, filings by filing date
- The replay driver: N simulated days, deterministic, resumable
- Exact RFC 8785 semantic-digest comparison across distinct immutable RunEnvelopes
- Network-denied exact recording lookup; a miss is incomplete and never calls live services
- Synthetic world: fictional entities, injected events (contradiction on day 12, 49->51% creep on day 20), perfect labels
- Both behind the same Source port

## Does not own
- Letting a document published after as_of reach a researcher.
- Using synthetic labels as if they were real-world ground truth.
- Treating run IDs, traces, timing, cost, paths, or signatures as semantic replay output.
