import { useEffect, useState } from "react";
import type {
  RunActivity,
  WorkbenchRun,
} from "../../../../packages/contracts-codegen/generated/typescript/index";
import {
  loadConfig,
  loadEvents,
  loadRuns,
  request,
  type Configuration,
} from "./client";

export const terminal = new Set([
  "completed",
  "partial",
  "failed",
  "cancelled",
]);
export const workflowOf = (run: WorkbenchRun) =>
  run.request.workflow ?? "research";

export function useRunSession(workflow: "research" | "brain") {
  const [config, setConfig] = useState<Configuration | null>(null);
  const [runs, setRuns] = useState<WorkbenchRun[]>([]);
  const [active, setActive] = useState<WorkbenchRun | null>(null);
  const [events, setEvents] = useState<RunActivity[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    Promise.all([loadConfig(), loadRuns()])
      .then(async ([settings, history]) => {
        const id = new URLSearchParams(location.search).get("run");
        const selected = id
          ? await request<WorkbenchRun>(`/runs/${encodeURIComponent(id)}`)
          : null;
        if (!live) return;
        setConfig(settings);
        setRuns(history.filter((run) => workflowOf(run) === workflow));
        if (selected && workflowOf(selected) === workflow) setActive(selected);
      })
      .catch((cause) => {
        if (live) setError(cause.message);
      });
    return () => {
      live = false;
    };
  }, [workflow]);
  useEffect(() => {
    setEvents([]);
    if (!active) return;
    let live = true;
    let stream: EventSource | undefined;
    // The stream's "done" event normally ends a run. If the API restarts, the browser gives up
    // on the stream for good, so a slow status check still notices the run finishing.
    const fallback = terminal.has(active.status)
      ? undefined
      : window.setInterval(() => {
          if (stream && stream.readyState !== EventSource.CLOSED) return;
          request<WorkbenchRun>(`/runs/${active.run_id}`)
            .then((run) => {
              if (live && run.status !== active.status) setActive(run);
            })
            .catch(() => undefined);
        }, 5000);
    loadEvents(active.run_id)
      .then((initial) => {
        if (!live) return;
        setEvents(initial);
        if (terminal.has(active.status)) return;
        stream = new EventSource(
          `/api/v1/workbench/runs/${active.run_id}/stream?after=${initial.at(-1)?.sequence ?? 0}`,
        );
        stream.onmessage = (message) => {
          const event = JSON.parse(message.data) as RunActivity;
          setEvents((current) =>
            current.some((row) => row.sequence === event.sequence)
              ? current
              : [...current, event],
          );
        };
        stream.addEventListener("done", () => {
          stream?.close();
          Promise.all([
            request<WorkbenchRun>(`/runs/${active.run_id}`),
            loadRuns(),
          ])
            .then(([run, history]) => {
              if (live) {
                setActive(run);
                setRuns(
                  history.filter((item) => workflowOf(item) === workflow),
                );
              }
            })
            .catch((cause) => {
              if (live) setError(cause.message);
            });
        });
      })
      .catch((cause) => {
        if (live) setError(cause.message);
      });
    return () => {
      live = false;
      stream?.close();
      if (fallback) window.clearInterval(fallback);
    };
  }, [active?.run_id, active?.status, workflow]);
  function select(run: WorkbenchRun | null) {
    setActive(run);
    history.replaceState(
      null,
      "",
      location.pathname + (run ? `?run=${run.run_id}` : ""),
    );
  }
  function started(run: WorkbenchRun) {
    select(run);
    setRuns((current) => [
      run,
      ...current.filter((item) => item.run_id !== run.run_id),
    ]);
  }
  return { config, runs, active, events, error, setError, select, started };
}
