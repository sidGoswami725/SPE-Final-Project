// Client-side playback of a fetched timeline: a pure state machine. The React hook (usePlayback) only
// adds the single timer that dispatches `tick`.

export const SPEEDS = [0.5, 1, 2, 4, 8] as const;
export type Speed = (typeof SPEEDS)[number];
export const DEFAULT_SPEED: Speed = 1;
/** At 1x, one timeline entry per second. */
export const BASE_INTERVAL_MS = 1000;

export type PlaybackStatus = "ready" | "playing" | "paused" | "finished";

export interface PlaybackState {
  length: number; // timeline entries
  position: number; // entries revealed so far: 0 (nothing yet) .. length (all)
  status: PlaybackStatus;
  speed: Speed;
}

export type PlaybackAction =
  | { type: "play" } // start from the beginning, or resume after a pause
  | { type: "pause" }
  | { type: "tick" } // reveal the next entry (from the timer)
  | { type: "reset" } // back to the initial state; the speed is kept
  | { type: "speed"; speed: Speed }
  | { type: "seek"; position: number }; // user jump (e.g. to the chase); never used by the timer

export function initialPlayback(length: number, speed: Speed = DEFAULT_SPEED): PlaybackState {
  return { length, position: 0, status: length > 0 ? "ready" : "finished", speed };
}

export function playbackReducer(state: PlaybackState, action: PlaybackAction): PlaybackState {
  switch (action.type) {
    case "play":
      if (state.status === "ready") return advance({ ...state, status: "playing" }); // first entry at once
      if (state.status === "paused") return { ...state, status: "playing" };
      return state;
    case "pause":
      return state.status === "playing" ? { ...state, status: "paused" } : state;
    case "tick":
      return state.status === "playing" ? advance(state) : state;
    case "reset":
      return initialPlayback(state.length, state.speed);
    case "speed":
      return SPEEDS.includes(action.speed) ? { ...state, speed: action.speed } : state;
    case "seek": {
      const position = Math.min(Math.max(Math.trunc(action.position), 0), state.length);
      if (position === state.length) return { ...state, position, status: "finished" };
      if (position === 0) return { ...state, position, status: "ready" };
      return { ...state, position, status: state.status === "playing" ? "playing" : "paused" };
    }
  }
}

/** One entry forward; reaching the last entry finishes playback (the timer stops itself). */
function advance(state: PlaybackState): PlaybackState {
  const position = Math.min(state.position + 1, state.length);
  return { ...state, position, status: position >= state.length ? "finished" : state.status };
}

export function intervalMs(speed: Speed): number {
  return BASE_INTERVAL_MS / speed;
}
