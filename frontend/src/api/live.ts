// Simulated Live endpoints (backend/app/simulated_live.py). Same-origin paths, like the rest of the client.
// The cursor is passed through untouched: in the JSON body for advance, as a query parameter for state.

import { request } from "./client";
import type { LiveMatchList, LiveStateResponse, LiveStepResponse } from "./types";

const base = (matchId: string) => `/api/simulated-live/${encodeURIComponent(matchId)}`;

export const listLiveMatches = (signal?: AbortSignal) =>
  request<LiveMatchList>("/api/simulated-live/matches", { signal });

/** A new session at position 0 (nothing revealed). */
export const startLive = (matchId: string, signal?: AbortSignal) =>
  request<LiveStepResponse>(`${base(matchId)}/start`, { method: "POST", signal });

/** The next entry, given the latest cursor exactly as the server sent it. */
export const advanceLive = (matchId: string, cursor: string, signal?: AbortSignal) =>
  request<LiveStepResponse>(`${base(matchId)}/advance`, {
    method: "POST",
    body: JSON.stringify({ cursor }),
    headers: { "Content-Type": "application/json" },
    signal,
  });

/** Every entry revealed up to the cursor's position (recovery after a reload or a doubtful response). */
export const getLiveState = (matchId: string, cursor: string, signal?: AbortSignal) =>
  request<LiveStateResponse>(`${base(matchId)}/state?${new URLSearchParams({ cursor })}`, { signal });

export interface LiveApi {
  start: typeof startLive;
  advance: typeof advanceLive;
  state: typeof getLiveState;
}

export const liveApi: LiveApi = { start: startLive, advance: advanceLive, state: getLiveState };
