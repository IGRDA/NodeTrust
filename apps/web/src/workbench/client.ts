import { readJsonResponse } from "../api/http";
import type {
  ConsoleQuery,
  ConsoleResult,
  ResearchRunRequest,
  RunActivity,
  WorkbenchRun,
} from "../../../../packages/contracts-codegen/generated/typescript/index";

const root = "/api/v1/workbench";
export async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(
    root + path,
    body === undefined
      ? undefined
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  return readJsonResponse<T>(response);
}
export interface ModelChoice {
  id: string;
  provider: string;
  model: string;
  paid: boolean;
  available: boolean;
}
export interface Configuration {
  models: ModelChoice[];
  worker_ready: boolean;
  ingestion_ready: boolean;
  langfuse_url: string;
}
export const loadConfig = () => request<Configuration>("/config");
export const loadRuns = () => request<WorkbenchRun[]>("/runs");
export const startRun = (value: ResearchRunRequest) =>
  request<WorkbenchRun>("/runs", value);
export const cancelRun = (id: string) =>
  request<WorkbenchRun>(`/runs/${id}/cancel`, {});
export const executeQuery = (value: ConsoleQuery) =>
  request<ConsoleResult>("/query", value);
export const loadEvents = (id: string) =>
  request<RunActivity[]>(`/runs/${id}/events`);
