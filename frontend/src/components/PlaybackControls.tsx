import { SPEEDS, type PlaybackAction, type PlaybackState, type Speed } from "../lib/playback";
import { Icon, type IconName } from "./match/Icon";
import { Transport } from "./match/Transport";

// Historical Replay's controls inside the shared controls bar. The actions dispatched are unchanged:
// play / pause / resume, "watch again" (reset + play), reset, jump to the chase (seek), and speed.

interface Props {
  playback: PlaybackState;
  dispatch: (action: PlaybackAction) => void;
  chaseStart: number; // position just before the chase start entry
  label: string; // what the current position is, e.g. "1st innings · 3.2 overs"
}

export function PlaybackControls({ playback, dispatch, chaseStart, label }: Props) {
  const { status, position, length, speed } = playback;
  const primary: { text: string; icon: IconName; action: PlaybackAction | null } =
    status === "playing"
      ? { text: "Pause", icon: "pause", action: { type: "pause" } }
      : status === "paused"
        ? { text: "Resume", icon: "play", action: { type: "play" } }
        : status === "finished"
          ? { text: "Watch again", icon: "replay", action: null }
          : { text: "Play", icon: "play", action: { type: "play" } };
  const percent = length ? Math.round((position / length) * 100) : 0;

  return (
    <Transport
      label="Replay controls"
      status={
        <>
          <span className="transport__label">{label}</span>
          <span className="transport__count tabular">
            {position} / {length}
          </span>
        </>
      }
    >
      <div className="transport__buttons">
        <button
          type="button"
          className="button button--primary transport__primary"
          onClick={() => {
            if (primary.action) dispatch(primary.action);
            else {
              dispatch({ type: "reset" });
              dispatch({ type: "play" });
            }
          }}
        >
          <Icon name={primary.icon} />
          {primary.text}
        </button>
        <button
          type="button"
          className="button button--quiet"
          onClick={() => dispatch({ type: "reset" })}
          disabled={position === 0}
          title="Back to the start"
        >
          <Icon name="reset" />
          <span className="button__text">Reset</span>
        </button>
        <button
          type="button"
          className="button button--quiet"
          onClick={() => dispatch({ type: "seek", position: chaseStart })}
          disabled={position >= chaseStart}
          title="Skip the first innings and start at the chase"
        >
          <Icon name="skip" />
          <span className="button__text">Jump to chase</span>
        </button>
      </div>
      <div className="speed" role="radiogroup" aria-label="Playback speed">
        {SPEEDS.map((s: Speed) => (
          <button
            key={s}
            type="button"
            role="radio"
            aria-checked={s === speed}
            className={`speed__option${s === speed ? " speed__option--active" : ""}`}
            onClick={() => dispatch({ type: "speed", speed: s })}
          >
            {s}x
          </button>
        ))}
      </div>
      <div className="progress">
        <div
          className="progress__track"
          role="progressbar"
          aria-label="Replay progress"
          aria-valuemin={0}
          aria-valuemax={length}
          aria-valuenow={position}
          aria-valuetext={`${position} of ${length} timeline entries`}
        >
          <div className="progress__fill" style={{ width: `${percent}%` }} />
          {length > 0 && (
            <div className="progress__marker" style={{ left: `${(chaseStart / length) * 100}%` }} title="Chase starts" />
          )}
        </div>
      </div>
    </Transport>
  );
}
