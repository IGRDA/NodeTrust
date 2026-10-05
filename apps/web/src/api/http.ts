/** Keep gateway failures readable instead of exposing JSON parser errors or HTML. */
export async function readJsonResponse<T>(response: Response): Promise<T> {
  const contentType = response.headers.get("content-type") ?? "";
  if (!/\bapplication\/(?:[\w.-]+\+)?json\b/i.test(contentType)) {
    throw new Error(
      `The API returned an unexpected response (HTTP ${response.status}). Check that the local API is running and the web app is connected to it.`,
    );
  }
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    throw new Error("The API returned invalid JSON. Retry after checking the local API.");
  }
  if (!response.ok) {
    const detail = value && typeof value === "object" && "detail" in value ? value.detail : null;
    throw new Error(typeof detail === "string" ? detail : `Request failed (HTTP ${response.status}).`);
  }
  return value as T;
}
