import type { LiveController, LiveControllerState } from "../../lib/liveController";
import type { MatchView } from "../../lib/matchView";
import { SPEEDS, type Speed } from "../../lib/playback";
import { Icon, type IconName } from "../match/Icon";
import { Transport } from "../match/Transport";

// Simulated Live's controls inside the shared controls bar. Every button maps to one controller action;
// the controller ignores anything sent while a request is in flight. There is no progress bar: the length
// of the match is not known until it ends, so progress is shown by phase.

type Primary = { text: string; icon: IconName; run: (() => void) | null };

export function primaryAction(state: LiveControllerState, c: LiveController): Primary {
  const { data, request, playing, ended, error, heldAtBreak } = state;
  const status = data?.session.status;
  if (request === "start") return { text: "Starting…", icon: "play", run: null };
  if (request === "restore" && !data) return { text: "Resuming…", icon: "play", run: null };
  if (ended || !data) return { text: ended ? "New simulation" : "Start simulation", icon: "play", run: () => c.start() };
  if (status === "finished") return { text: "New simulation", icon: "replay", run: () => c.start() };
  if (error?.retry) return { text: "Try again", icon: "replay", run: () => c.retry() };
  if (playing) return { text: "Pause", icon: "pause", run: () => c.pause() };
  if (heldAtBreak || status === "innings_break") return { text: "Continue to the chase", icon: "play", run: () => c.play() };
  return { text: data.session.position === 0 ? "Play" : "Resume", icon: "play", run: () => c.play() };
}

export function canStep(state: LiveControllerState): boolean {
  const { data, request, playing, ended, error } = state;
  return !!data && !request && !playing && !ended && !error && data.session.status !== "finished";
}

/** Where the simulation is, e.g. "1st innings · 3.2 overs" (overs as on the scoreboard). */
export function liveLabel(state: LiveControllerState, view: MatchView): string {
  if (!state.data) return state.ended ? "Simulation ended" : "Ready to start";
  switch (view.phase) {
    case "pre_match":
      return "Ready for the first ball";
    case "first_innings":
      return `1st innings · ${view.battingOvers} overs`;
    case "innings_break":
      return "Innings break";
    case "chase":
      return view.items.at(-1)?.kind === "chase_start" ? "Chase about to start" : `Chase · ${view.battingOvers} overs`;
    case "finished":
      return "Match complete";
  }
}

const STEPS = [
  { phase: "first_innings", label: "1st innings" },
  { phase: "innings_break", label: "Break" },
  { phase: "chase", label: "Chase" },
  { phase: "finished", label: "Result" },
] as const;

function PhaseSteps({ phase }: { phase: MatchView["phase"] }) {
  const current = STEPS.findIndex((s) => s.phase === phase); // -1 before the first ball
  return (
    <ol className="phase-steps" aria-label="Match progress">
      {STEPS.map((s, i) => (
        <li
          key={s.phase}
          className={`phase-steps__step${i < current ? " phase-steps__step--done" : ""}${i === current ? " phase-steps__step--current" : ""}`}
          aria-current={i === current ? "step" : undefined}
        >
          {s.label}
        </li>
      ))}
    </ol>
  );
}

export function LiveControls({ state, controller, view }: { state: LiveControllerState; controller: LiveController; view: MatchView }) {
  const primary = primaryAction(state, controller);
  const { data, request, ended } = state;
  const inProgress = !!data && !ended && data.session.status !== "finished";
  const position = data?.session.position ?? 0;

  return (
    <Transport
      label="Simulation controls"
      status={
        <>
          <span className="transport__label" aria-live="polite">
            {liveLabel(state, view)}
          </span>
          <span className="transport__count tabular">
            {request ? (
              <span className="transport__waiting">
                <span className="spinner spinner--sm" aria-hidden="true" />
                Waiting for the server
              </span>
            ) : (
              data && `${position} revealed`
            )}
          </span>
        </>
      }
    >
      <div className="transport__buttons">
        <button
          type="button"
          className="button button--primary transport__primary"
          onClick={() => primary.run?.()}
          disabled={!primary.run}
          aria-busy={!primary.run || undefined}
        >
          <Icon name={primary.icon} />
          {primary.text}
        </button>
        <button
          type="button"
          className="button button--quiet"
          onClick={() => controller.step()}
          disabled={!canStep(state)}
          title="Ask the server for the next ball"
        >
          <Icon name="step" />
          <span className="button__text">Next ball</span>
        </button>
        {inProgress && (
          <button
            type="button"
            className="button button--quiet"
            onClick={() => controller.start({ play: false })}
            disabled={request !== null}
            title="Discard this simulation and start again from the first ball"
          >
            <Icon name="reset" />
            <span className="button__text">Restart</span>
          </button>
        )}
      </div>
      <div className="speed" role="radiogroup" aria-label="Simulation speed">
        {SPEEDS.map((s: Speed) => (
          <button
            key={s}
            type="button"
            role="radio"
            aria-checked={s === state.speed}
            className={`speed__option${s === state.speed ? " speed__option--active" : ""}`}
            onClick={() => controller.setSpeed(s)}
          >
            {s}x
          </button>
        ))}
      </div>
      <div className="progress">
        <PhaseSteps phase={data ? view.phase : "pre_match"} />
      </div>
    </Transport>
  );
}
