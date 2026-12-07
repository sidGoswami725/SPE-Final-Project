import { useEffect, useState, useSyncExternalStore } from "react";
import { liveApi, type LiveApi } from "../api/live";
import { LiveController, type LiveControllerState, type StorageLike } from "../lib/liveController";

function sessionStore(): StorageLike | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/**
 * One Simulated Live session for one match. The page is keyed by match id, so switching match creates a new
 * controller; leaving the page disposes of it (its timer stops and late responses are ignored). On mount a
 * stored session is recovered through the state endpoint; a new one is never started without the user.
 */
export function useLiveSession(matchId: string, api: LiveApi = liveApi): [LiveControllerState, LiveController] {
  const [controller] = useState(() => new LiveController(matchId, api, sessionStore()));
  useEffect(() => {
    controller.restore();
    return () => controller.dispose();
  }, [controller]);
  const state = useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
  return [state, controller];
}
