import { SPEEDS, type PlaybackAction, type PlaybackState, type Speed } from "../lib/playback";

interface Props {
  playback: PlaybackState;
  dispatch: (action: PlaybackAction) => void;
  chaseStart: number; // position just before the chase start entry
  label: string; // what the current position is, e.g. "1st innings · over 3.2"
}

export function PlaybackControls({ playback, dispatch, chaseStart, label }: Props) {
  const { status, position, length, speed } = playback;
  const primary =
    status === "playing"
      ? { text: "❚❚ Pause", action: { type: "pause" } as const }
      : status === "paused"
        ? { text: "▶ Resume", action: { type: "play" } as const }
        : status === "finished"
          ? { text: "↺ Watch again", action: null }
          : { text: "▶ Play", action: { type: "play" } as const };
  const percent = length ? Math.round((position / length) * 100) : 0;

  return (
    <div className="controls card" role="group" aria-label="Replay controls">
      <div className="controls__buttons">
        <button
          type="button"
          className="button button--primary controls__primary"
          onClick={() => {
            if (primary.action) dispatch(primary.action);
            else {
              dispatch({ type: "reset" });
              dispatch({ type: "play" });
            }
          }}
        >
          {primary.text}
        </button>
        <button type="button" className="button" onClick={() => dispatch({ type: "reset" })} disabled={position === 0}>
          ↺ Reset
        </button>
        <button
          type="button"
          className="button"
          onClick={() => dispatch({ type: "seek", position: chaseStart })}
          disabled={position >= chaseStart}
          title="Skip the first innings and start at the chase"
        >
          ⏭ Jump to chase
        </button>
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
        <div className="progress__text">
          <span>{label}</span>
          <span className="muted">
            {position} / {length}
          </span>
        </div>
      </div>
    </div>
  );
}
