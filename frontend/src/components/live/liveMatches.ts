// The Simulated Live match list (70 pre-match summaries) is loaded once per session and shared by the list
// page and the match page, which has no single-match endpoint of its own.

import { listLiveMatches } from "../../api/live";
import type { LiveMatchList } from "../../api/types";

let cached: Promise<LiveMatchList> | null = null;

export function loadLiveMatches(signal: AbortSignal): Promise<LiveMatchList> {
  if (!cached) {
    cached = listLiveMatches();
    cached.catch(() => (cached = null)); // a failed load is tried again next time
  }
  const shared = cached;
  return new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
    shared.then(resolve, reject);
  });
}

/** Test hook: forget the cached list. */
export function resetLiveMatches(): void {
  cached = null;
}
