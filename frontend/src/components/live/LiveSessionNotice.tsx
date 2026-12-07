import type { LiveControllerState, LiveErrorKind } from "../../lib/liveController";

// What went wrong with the session, in plain words, and what the user can do. A session the server will
// not continue is never replaced silently: the user starts a new simulation themselves.

const TEXT: Record<LiveErrorKind, { title: string; body: string }> = {
  network: {
    title: "Cannot reach the server",
    body: "Playback is paused. Nothing was skipped: trying again asks for the same next ball.",
  },
  unavailable: {
    title: "Simulated Live is unavailable right now",
    body: "The server is not ready to run simulations (it may still be loading the model). Playback is paused; try again in a moment.",
  },
  server: {
    title: "The server had a problem",
    body: "Playback is paused. Trying again asks for the same next ball.",
  },
  expired: {
    title: "This simulation has expired",
    body: "Simulations are kept for a limited time. Start a new simulation to watch the match again from the first ball.",
  },
  invalid: {
    title: "This simulation can no longer be continued",
    body: "The server did not accept this session. Start a new simulation to watch the match from the first ball.",
  },
  conflict: {
    title: "The server's model or match data has changed",
    body: "This simulation was started with a different version, so it cannot continue. Start a new simulation.",
  },
  not_found: {
    title: "This match is not available",
    body: "It is not in the Simulated Live set on this server.",
  },
  bad_request: {
    title: "The server rejected the request",
    body: "Start a new simulation to continue.",
  },
};

export function LiveSessionNotice({
  state,
  onRetry,
  onRestart,
}: {
  state: LiveControllerState;
  onRetry: () => void;
  onRestart: () => void;
}) {
  const { error } = state;
  if (!error) return null;
  const text = TEXT[error.kind];
  return (
    <div className={`session-notice${error.retry ? "" : " session-notice--ended"}`} role="alert">
      <div>
        <p className="session-notice__title">{text.title}</p>
        <p className="session-notice__body">{text.body}</p>
        {error.message && <p className="session-notice__detail">Server: {error.message}</p>}
      </div>
      <div className="session-notice__actions">
        {error.retry ? (
          <button type="button" className="button" onClick={onRetry} disabled={state.request !== null}>
            Try again
          </button>
        ) : (
          error.kind !== "not_found" && (
            <button type="button" className="button button--primary" onClick={onRestart} disabled={state.request !== null}>
              Start a new simulation
            </button>
          )
        )}
      </div>
    </div>
  );
}
