import { useEffect, useReducer } from "react";
import { initialPlayback, intervalMs, playbackReducer, type PlaybackAction, type PlaybackState } from "../lib/playback";

/**
 * Playback over `length` timeline entries. At most one timer exists: it runs only while playing, is
 * replaced when the speed changes, and is cleared on pause, finish and unmount (e.g. leaving the replay
 * or switching match: the replay page is keyed by match id, so a new match gets a fresh hook).
 */
export function usePlayback(length: number): [PlaybackState, (action: PlaybackAction) => void] {
  const [state, dispatch] = useReducer(playbackReducer, length, initialPlayback);

  const playing = state.status === "playing";
  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(() => dispatch({ type: "tick" }), intervalMs(state.speed));
    return () => window.clearInterval(timer);
  }, [playing, state.speed]);

  return [state, dispatch];
}
