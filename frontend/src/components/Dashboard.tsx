import type { MatchDetail, ReplayTimeline, TimelineDelivery } from "../api/types";
import type { Frame } from "../lib/frames";
import { describeExtras, formatDate, formatOvers, formatProbability, formatRate, formatResult } from "../lib/format";

// The replay dashboard. Every number shown comes from the timeline entry revealed so far (via Frame);
// nothing is recomputed except display clamping (runs/balls remaining never shown below 0).

export function ReplayHeader({ match, playing }: { match: MatchDetail; playing: boolean }) {
  return (
    <header className="replay-head">
      <div>
        <h1 className="match-head__title">
          <span className="match-head__team">
            <span className="team-swatch team-swatch--defend" aria-hidden="true" />
            {match.defending_team}
          </span>
          <span className="match-head__vs">v</span>
          <span className="match-head__team">
            <span className="team-swatch team-swatch--chase" aria-hidden="true" />
            {match.chasing_team}
          </span>
        </h1>
        <p className="muted replay-head__meta">
          {match.venue} · {formatDate(match.date)} · Season {match.season}
        </p>
      </div>
      <p className={`replay-badge${playing ? " replay-badge--playing" : ""}`}>
        <span className="replay-badge__dot" aria-hidden="true" />
        Simulated live — historical replay
        <span className="replay-badge__date">of {formatDate(match.date)}</span>
      </p>
    </header>
  );
}

export function ScoreCard({ frame, replay }: { frame: Frame; replay: ReplayTimeline }) {
  const { batting, phase, firstInnings, target } = frame;
  const inChase = phase === "chase" || phase === "finished";
  const phaseLabel = {
    pre_match: "Before the first ball",
    first_innings: "First innings",
    innings_break: "Innings break",
    chase: "Second innings · the chase",
    finished: "Match complete",
  }[phase];
  const shown = phase === "innings_break" ? firstInnings : batting;
  const side = inChase ? "chase" : "defend";
  const team = shown?.team ?? replay.defending_team;

  return (
    <div className="card score-card">
      <h2 className="card__title">{phaseLabel}</h2>
      <p className="score-card__team">
        <span className={`team-swatch team-swatch--${side}`} aria-hidden="true" />
        {team}
        {phase === "innings_break" ? " (innings complete)" : ""}
      </p>
      <p className="score-card__score">
        {shown ? `${shown.runs}/${shown.wickets}` : "0/0"}
        <span className="score-card__overs">
          {" "}
          {formatOvers(shown?.legalBalls ?? 0)} ov
        </span>
      </p>
      {inChase && target !== null && (
        <p className="score-card__target">
          Target <strong>{target}</strong>
          {firstInnings && (
            <span className="muted">
              {" "}
              · {firstInnings.team} {firstInnings.runs}/{firstInnings.wickets} ({formatOvers(firstInnings.legalBalls)} ov)
            </span>
          )}
        </p>
      )}
      {phase === "innings_break" && target !== null && (
        <p className="score-card__target">
          {replay.chasing_team} need <strong>{target}</strong> to win
        </p>
      )}
    </div>
  );
}

export function ChaseCard({ frame, replay }: { frame: Frame; replay: ReplayTimeline }) {
  const s = frame.chaseState;
  if (!s) {
    return (
      <div className="card chase-card">
        <h2 className="card__title">Chase situation</h2>
        <p className="muted">
          {frame.target !== null
            ? `${replay.chasing_team} will chase ${frame.target}. The chase begins next.`
            : `Shown once ${replay.chasing_team} begin their chase in the second innings.`}
        </p>
      </div>
    );
  }
  const stats = [
    { label: "Runs needed", value: String(Math.max(0, s.runs_remaining)) },
    { label: "Balls left", value: String(Math.max(0, s.balls_remaining)) },
    { label: "Wickets left", value: String(Math.max(0, s.wickets_remaining)) },
    { label: "Run rate", value: formatRate(s.current_run_rate) },
    { label: "Required rate", value: formatRate(s.required_run_rate) },
  ];
  return (
    <div className="card chase-card">
      <h2 className="card__title">Chase situation</h2>
      <dl className="stats">
        {stats.map((st) => (
          <div key={st.label} className="stat">
            <dt>{st.label}</dt>
            <dd>{st.value}</dd>
          </div>
        ))}
      </dl>
      {s.required_run_rate === null && <p className="muted chase-card__note">The chase is decided.</p>}
    </div>
  );
}

export function ProbabilityCard({ frame, replay }: { frame: Frame; replay: ReplayTimeline }) {
  const p = frame.probability;
  const points = frame.chasePoints;
  const previous = points.length >= 2 ? points[points.length - 2]!.probability : null;
  const delta = p !== null && previous !== null ? Math.round((p - previous) * 100) : null;

  return (
    <div className="card prob-card">
      <h2 className="card__title">Win probability</h2>
      {p === null ? (
        <>
          <p className="prob-card__unavailable">Not yet available</p>
          <p className="muted">
            The model estimates the chasing team's chances during the second innings. It starts when{" "}
            {replay.chasing_team} begin their chase.
          </p>
        </>
      ) : (
        <>
          <p className="prob-card__perspective">
            <span className="team-swatch team-swatch--chase" aria-hidden="true" />
            Chance that <strong>{replay.chasing_team}</strong> (chasing) win
          </p>
          <p className="prob-card__hero">
            {formatProbability(p)}
          </p>
          <p className="prob-card__delta muted">
            {frame.outcome
              ? "Final: the chase is decided"
              : delta === null
                ? "Before the first ball of the chase"
                : delta === 0
                  ? "No change since the last ball"
                  : `${delta > 0 ? "▲" : "▼"} ${Math.abs(delta)} point${Math.abs(delta) === 1 ? "" : "s"} since the last ball`}
          </p>
          <div className="split" aria-hidden="true">
            {/* a part with no share draws nothing */}
            {p > 0 && <div className="split__part split__part--chase" style={{ flexGrow: p }} />}
            {p < 1 && <div className="split__part split__part--defend" style={{ flexGrow: 1 - p }} />}
          </div>
          <div className="split__legend">
            <span>
              <span className="team-swatch team-swatch--chase" aria-hidden="true" />
              {replay.chasing_team} {formatProbability(p)}
            </span>
            <span>
              <span className="team-swatch team-swatch--defend" aria-hidden="true" />
              {replay.defending_team} {formatProbability(1 - p)}
            </span>
          </div>
        </>
      )}
    </div>
  );
}

export function DeliveryCard({ delivery }: { delivery: TimelineDelivery | null }) {
  if (!delivery) {
    return (
      <div className="card delivery-card">
        <h2 className="card__title">Latest delivery</h2>
        <p className="muted">No ball bowled yet in this innings.</p>
      </div>
    );
  }
  const d = delivery.delivery;
  const extras = describeExtras(d.extras);
  return (
    <div className="card delivery-card">
      <h2 className="card__title">
        Latest delivery · {delivery.innings === 1 ? "1st" : "2nd"} innings, over {delivery.over}.{delivery.ball_in_over}
        {delivery.legal_ball_number === null ? " (not a legal ball)" : ""}
      </h2>
      <div className="delivery-card__row">
        <span className={`event-chip${d.wickets.some((w) => w.kind !== "retired hurt" && w.kind !== "retired not out") ? " event-chip--wicket" : ""}`}>
          {delivery.event}
        </span>
        <div>
          <p className="delivery-card__players">
            <strong>{delivery.bowler}</strong> <span className="muted">to</span> <strong>{delivery.batter}</strong>
          </p>
          <p className="muted">
            {d.runs_total} run{d.runs_total === 1 ? "" : "s"} from the ball
            {d.runs_batter > 0 ? ` · ${d.runs_batter} off the bat` : ""}
            {extras.length ? ` · extras: ${extras.join(", ")}` : ""}
          </p>
        </div>
      </div>
      {d.wickets.length > 0 && (
        <ul className="delivery-card__wickets">
          {d.wickets.map((w, i) => (
            <li key={i}>
              <strong>{w.player_out}</strong> — {w.kind}
              {w.fielders.length ? ` (${w.fielders.join(", ")})` : ""}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function InningsBreakBanner({ frame, replay }: { frame: Frame; replay: ReplayTimeline }) {
  const first = frame.firstInnings;
  return (
    <div className="banner banner--break" role="status">
      <p className="banner__title">Innings break</p>
      <p>
        {first ? `${first.team} posted ${first.runs}/${first.wickets} in ${formatOvers(first.legalBalls)} overs. ` : ""}
        {replay.chasing_team} need <strong>{frame.target}</strong> to win.
      </p>
    </div>
  );
}

export function ResultBanner({ frame, match }: { frame: Frame; match: MatchDetail }) {
  const won = frame.outcome === "chase_won";
  const final = frame.batting;
  const recorded = formatResult(match);
  // The recorded margin is used only when it agrees with the timeline's outcome.
  const consistent = (match.winner === match.chasing_team) === won;
  return (
    <div className={`banner banner--${won ? "won" : "lost"}`} role="status" aria-live="polite">
      <p className="banner__title">{won ? "Chase successful" : "Chase failed"}</p>
      <p>
        {consistent && recorded ? recorded : `${won ? match.chasing_team : match.defending_team} won`}.{" "}
        {final && (
          <>
            {match.chasing_team} finished on {final.runs}/{final.wickets} in {formatOvers(final.legalBalls)} overs, chasing{" "}
            {frame.target}.
          </>
        )}
      </p>
    </div>
  );
}
