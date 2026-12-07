// The only module that talks to the backend. Paths are same-origin: the Vite dev server (and nginx in
// production) forwards /api, /health and /version to FastAPI.

import type {
  Health,
  MatchDetail,
  MatchList,
  PredictRequest,
  PredictResponse,
  ReplayTimeline,
  Version,
} from "./types";

export class ApiError extends Error {
  readonly status: number; // 0 when the backend could not be reached at all

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** A readable message from FastAPI's error body: `{"detail": "..."}` or a list of validation errors. */
export function errorMessage(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const msgs = detail.map((d) => (d as { msg?: unknown })?.msg).filter((m): m is string => typeof m === "string");
    if (msgs.length) return msgs.join("; ");
  }
  if (status === 404) return "Not found";
  if (status === 503) return "The service is temporarily unavailable";
  if (status >= 500) return "The server had a problem";
  return `Request failed (HTTP ${status})`;
}

export async function request<T>(path: string, init: RequestInit = {}, okStatuses: number[] = []): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers: { Accept: "application/json", ...init.headers } });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError(0, "Cannot reach the server. Check that the backend is running.");
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    // a non-JSON body (e.g. a proxy error page); handled below
  }
  if (!response.ok && !okStatuses.includes(response.status)) {
    // Vite's dev proxy answers 500/502/504 with an empty body when the backend is down.
    if (body === null && response.status >= 500) {
      throw new ApiError(0, "Cannot reach the server. Check that the backend is running.");
    }
    throw new ApiError(response.status, errorMessage(response.status, body));
  }
  if (body === null) throw new ApiError(response.status, "The server sent an unreadable response");
  return body as T;
}

/** Health is reported in the body for 200 (ready) and 503 (not ready) alike. */
export const getHealth = (signal?: AbortSignal) => request<Health>("/health", { signal }, [503]);

export const getVersion = (signal?: AbortSignal) => request<Version>("/version", { signal });

export function getMatches(filters: { season?: number; team?: string } = {}, signal?: AbortSignal) {
  const params = new URLSearchParams();
  if (filters.season !== undefined) params.set("season", String(filters.season));
  if (filters.team) params.set("team", filters.team);
  const query = params.toString();
  return request<MatchList>(`/api/matches${query ? `?${query}` : ""}`, { signal });
}

export const getMatch = (matchId: string, signal?: AbortSignal) =>
  request<MatchDetail>(`/api/matches/${encodeURIComponent(matchId)}`, { signal });

export const getReplay = (matchId: string, signal?: AbortSignal) =>
  request<ReplayTimeline>(`/api/matches/${encodeURIComponent(matchId)}/replay`, { signal });

/** One state's win probability. Not used by replay: the timeline already carries every probability. */
export const predict = (state: PredictRequest, signal?: AbortSignal) =>
  request<PredictResponse>("/api/predict", {
    method: "POST",
    body: JSON.stringify(state),
    headers: { "Content-Type": "application/json" },
    signal,
  });
