#!/usr/bin/env bash
# Local research workbench: host API (8001), database-free research worker, web app (5199),
# and the ingestion pair that makes "Add to database" work: the claim-set signer and the
# committer, each inside its sandbox-exec profile, plus the restricted proxy that is the
# committer's only route to its judge (the logged-in Claude Code CLI).
#
#   scripts/local-workbench.sh start|stop|status
#
# Prerequisites: `uv run nodetrust dev up` (PostgreSQL on 55432) and, for Cypher, the Neo4j
# stack from compose.graph.yaml. Credentials are read from .dev-secrets at start time and are
# never written to logs. Each process receives only the variables its role needs: the worker
# gets no database or graph credentials, and the API gets only the Neo4j reader account.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SECRETS="$ROOT/.dev-secrets"
PROFILE="$SECRETS/workbench-ingestion"
STATE="$ROOT/artifacts/local-workbench"
mkdir -p "$STATE" "$ROOT/artifacts/mailboxes/research-task"

value() { grep "^$1=" "$2" | head -1 | cut -d= -f2-; }
urlencode() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }

running() { [[ -f "$STATE/$1.pid" ]] && kill -0 "$(cat "$STATE/$1.pid")" 2>/dev/null; }

launch() {
  local name="$1"; shift
  if running "$name"; then echo "$name already running (pid $(cat "$STATE/$name.pid"))"; return; fi
  # A clean environment: only what the role needs, plus what the model CLIs need to find
  # their own subscription login (HOME, PATH).
  env -i HOME="$HOME" PATH="$PATH" USER="${USER:-}" LANG="${LANG:-en_US.UTF-8}" TERM=dumb "$@" \
    >"$STATE/$name.log" 2>&1 &
  echo $! >"$STATE/$name.pid"
  echo "started $name (pid $!, log artifacts/local-workbench/$name.log)"
}

start() {
  cd "$ROOT"
  local api_password neo4j=()
  api_password="$(urlencode "$(value NODETRUST_DEV_API_PASSWORD "$SECRETS/env")")"
  if [[ -f "$SECRETS/graph-reader.env" ]]; then
    neo4j=(
      NODETRUST_QUERY_NEO4J_URI="$(value NODETRUST_QUERY_NEO4J_URI "$SECRETS/graph-reader.env")"
      NODETRUST_QUERY_NEO4J_USER="$(value NODETRUST_QUERY_NEO4J_USER "$SECRETS/graph-reader.env")"
      NODETRUST_QUERY_NEO4J_PASSWORD="$(value NODETRUST_QUERY_NEO4J_PASSWORD "$SECRETS/graph-reader.env")"
    )
  fi

  launch api \
    NODETRUST_API_HOST=127.0.0.1 NODETRUST_API_PORT=8001 \
    NODETRUST_DATABASE_URL="postgresql://nodetrust_api:${api_password}@127.0.0.1:55432/nodetrust" \
    NODETRUST_RUN_CONFIG_PATH="$ROOT/experiments/configs/m1-live.json" \
    NODETRUST_MAILBOX_ROOT="$ROOT/artifacts/mailboxes/research-task" \
    NODETRUST_RETAINED_BLOB_ROOT="$SECRETS/research-blobs" \
    NODETRUST_WORKBENCH_ROOT="$ROOT/artifacts/workbench" \
    NODETRUST_WORKBENCH_INGEST_CONFIG="$PROFILE/run-config.json" \
    NODETRUST_WORKBENCH_UNSIGNED_MAILBOX="$PROFILE/unsigned" \
    NODETRUST_WORKBENCH_COMMANDS="$PROFILE/commands" \
    NODETRUST_WORKBENCH_RECEIPTS="$PROFILE/receipts" \
    NODETRUST_WORKBENCH_CONNECTION_HEALTH="$PROFILE/health" \
    NODETRUST_SOURCE_APPROVALS="$PROFILE/source-approvals.json" \
    ${neo4j[@]+"${neo4j[@]}"} \
    uv run --frozen nodetrust-api

  local search=()
  if [[ -s "$SECRETS/brave-search-key" ]]; then
    search=(NODETRUST_BRAVE_SEARCH_KEY="$(cat "$SECRETS/brave-search-key")")
  else
    echo "note: no .dev-secrets/brave-search-key; web search falls back to local SearXNG"
  fi

  launch worker \
    ${search[@]+"${search[@]}"} \
    NODETRUST_DISABLE_CLAUDE_DISCOVERY=1 \
    NODETRUST_WORKBENCH_ROOT="$ROOT/artifacts/workbench" \
    NODETRUST_SEARXNG_URL=http://127.0.0.1:8088 \
    NODETRUST_SEC_CONTACT_EMAIL="$(cat "$SECRETS/sec-contact-email")" \
    NODETRUST_WORKBENCH_INGEST_CONFIG="$PROFILE/run-config.json" \
    NODETRUST_WORKBENCH_UNSIGNED_MAILBOX="$PROFILE/unsigned" \
    NODETRUST_WORKBENCH_RECEIPTS="$PROFILE/receipts" \
    NODETRUST_SOURCE_APPROVALS="$PROFILE/source-approvals.json" \
    uv run --frozen nodetrust-workbench-worker

  launch web \
    NODETRUST_API_ORIGIN=http://127.0.0.1:8001 \
    "$ROOT/apps/web/node_modules/.bin/vite" --config "$ROOT/apps/web/vite.config.ts" \
    "$ROOT/apps/web" --host 127.0.0.1 --port 5199 --strictPort

  # --- Ingestion: proxy, then signer and committer in their sandboxes ---
  launch judge-proxy "$ROOT/.venv/bin/python" "$ROOT/scripts/judge_proxy.py" \
    --port 18089 --allow api.anthropic.com:443

  launch signer \
    sandbox-exec -f "$ROOT/infra/sandbox/workbench-signer.sb" -D PROFILE="$PROFILE" -D SECRETS="$SECRETS" \
    "$ROOT/.venv/bin/python" -m nodetrust_worker.workbench_connection signer --profile "$PROFILE"

  launch committer \
    HTTP_PROXY=http://127.0.0.1:18089 HTTPS_PROXY=http://127.0.0.1:18089 \
    NODETRUST_WORKBENCH_ROOT="$ROOT/artifacts/workbench" \
    sandbox-exec -f "$ROOT/infra/sandbox/workbench-committer.sb" -D PROFILE="$PROFILE" -D SECRETS="$SECRETS" \
    "$ROOT/.venv/bin/python" -m nodetrust_worker.workbench_connection committer --profile "$PROFILE"

  echo "Open http://localhost:5199"
}

# The API waits for open browser event streams on a graceful shutdown; after 10 seconds the
# process and its children (uv runs the server as a child) are stopped forcibly.
stop_one() {
  local pid="$1" waited=0
  kill "$pid" 2>/dev/null || return 0
  while kill -0 "$pid" 2>/dev/null && ((waited < 20)); do sleep 0.5; waited=$((waited + 1)); done
  if kill -0 "$pid" 2>/dev/null; then
    pkill -9 -P "$pid" 2>/dev/null || true
    kill -9 "$pid" 2>/dev/null || true
  fi
}

stop() {
  for name in committer signer judge-proxy web worker api; do
    if running "$name"; then stop_one "$(cat "$STATE/$name.pid")" && echo "stopped $name"; fi
    rm -f "$STATE/$name.pid"
  done
}

status() {
  for name in api worker web judge-proxy signer committer; do
    if running "$name"; then echo "$name: running (pid $(cat "$STATE/$name.pid"))"; else echo "$name: stopped"; fi
  done
  # The API's own verdict: both ingestion processes fresh and on the same frozen config.
  curl -fsS http://127.0.0.1:8001/workbench/config 2>/dev/null | python3 -c \
    'import json, sys; d = json.load(sys.stdin); print("worker ready:", d["worker_ready"], "| add to database ready:", d["ingestion_ready"])' \
    || echo "API not answering on 8001"
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
