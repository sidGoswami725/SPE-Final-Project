import type { ReactNode } from "react";
import type { TimelineItem } from "../../lib/deliveries";
import { formatProbability, formatRate } from "../../lib/format";
import type { InningsScore, Phase } from "../../lib/frames";
import type { MatchView } from "../../lib/matchView";
import { teamAbbreviation } from "../../lib/teams";
import { TeamBadge, TeamName, type Side } from "./Team";

// The scoreboard band: the focal point of a match. Score, phase and chase situation on top, the win
// probability bar below. Every value comes from the MatchView (i.e. from the backend); the only arithmetic is
// display clamping (runs and balls remaining are never shown below 0).

const PHASE_LABEL: Record<Phase, string> = {
  pre_match: "Pre-match",
  first_innings: "1st innings",
  innings_break: "Innings break",
  chase: "2nd innings · Chase",
  finished: "Result",
};

export function Scoreboard({ view }: { view: MatchView }) {
  const { phase } = view;
  return (
    <section className={`scoreboard scoreboard--${phase}`} aria-label="Scoreboard">
      <div className="scoreboard__body">
        <div className="scoreboard__main">
          <span className={`phase-chip phase-chip--${phase}`}>{PHASE_LABEL[phase]}</span>
          <MainScore view={view} />
        </div>
        <div className="scoreboard__situation">
          <Situation view={view} />
        </div>
      </div>
      <WinProbability view={view} />
      <p className="sr-only" aria-live="polite">
        {announce(view.items.at(-1), view)}
      </p>
    </section>
  );
}

function MainScore({ view }: { view: MatchView }) {
  const { phase, sides, batting, teams } = view;
  if (phase === "pre_match" || !batting) {
    return (
      <div className="scoreboard__pre">
        {sides ? (
          <>
            <TeamName name={sides.battingFirst} side="defend" size="lg" />
            <p className="scoreboard__note">Bat first</p>
          </>
        ) : (
          <>
            <p className="scoreboard__fixture">
              {teams[0]} <span className="muted">v</span> {teams[1]}
            </p>
            <p className="scoreboard__note">The batting order is revealed with the first ball.</p>
          </>
        )}
      </div>
    );
  }
  const inChase = phase === "chase" || phase === "finished";
  const side: Side = inChase ? "chase" : "defend";
  return (
    <>
      <TeamName name={batting.team} side={side} size="lg" />
      <Score score={batting} overs={view.battingOvers} />
      {phase === "innings_break" && <p className="scoreboard__note">Innings complete</p>}
    </>
  );
}

function Score({ score, overs }: { score: InningsScore; overs: string }) {
  return (
    <p className="score">
      {/* keyed spans restart their CSS animation only when that number changes */}
      <span className="score__runs" key={`r${score.runs}`}>
        {score.runs}
      </span>
      <span className="score__sep">/</span>
      <span className="score__wkts" key={`w${score.wickets}`}>
        {score.wickets}
      </span>
      <span className="score__overs">
        {overs}
        <span className="score__unit"> ov</span>
      </span>
    </p>
  );
}

function Situation({ view }: { view: MatchView }) {
  const { phase, sides, target, chaseState: s, firstInnings, firstInningsOvers, resultText } = view;
  const first = firstInnings && (
    <p className="situation__first">
      <TeamBadge name={firstInnings.team} side="defend" size="sm" />
      {firstInnings.runs}/{firstInnings.wickets}
      <span className="muted"> ({firstInningsOvers} ov)</span>
    </p>
  );

  switch (phase) {
    case "pre_match":
      return sides ? (
        <Stat label="Chasing">
          <TeamName name={sides.chasing} side="chase" size="sm" />
        </Stat>
      ) : (
        <Stat label="Batting order" note>
          Revealed with the first ball
        </Stat>
      );
    case "first_innings":
      return (
        <>
          {sides && (
            <Stat label="Bowling">
              <TeamName name={sides.chasing} side="chase" size="sm" />
            </Stat>
          )}
          <Stat label="Target" note>
            Set at the innings break
          </Stat>
        </>
      );
    case "innings_break":
      return (
        <div className="situation__headline">
          <p className="situation__target">
            <span className="situation__label">Target</span>
            <span className="situation__big">{target}</span>
          </p>
          {sides && (
            <p className="situation__need">
              {sides.chasing} need <strong>{target}</strong> to win
            </p>
          )}
        </div>
      );
    case "chase":
      return (
        <>
          <div className="situation__headline">
            <p className="situation__target">
              <span className="situation__label">Target</span>
              <span className="situation__big">{target}</span>
            </p>
            {s && (
              <p className="situation__need">
                Need <strong>{Math.max(0, s.runs_remaining)}</strong> off <strong>{Math.max(0, s.balls_remaining)}</strong>
              </p>
            )}
            {first}
          </div>
          {s && (
            <dl className="situation__stats">
              <StatItem label="Run rate" value={formatRate(s.current_run_rate)} />
              <StatItem label="Req. rate" value={formatRate(s.required_run_rate)} />
              <StatItem label="Wkts left" value={String(Math.max(0, s.wickets_remaining))} />
            </dl>
          )}
        </>
      );
    case "finished":
      return (
        <div className="situation__headline">
          <p className="situation__result">{resultText}</p>
          <p className="situation__need">
            Target <strong>{target}</strong>
            {view.outcome === "chase_won" ? " · chase completed" : " · chase fell short"}
          </p>
          {first}
        </div>
      );
  }
}

function Stat({ label, note, children }: { label: string; note?: boolean; children: ReactNode }) {
  return (
    <div className="situation__stat">
      <span className="situation__label">{label}</span>
      <span className={note ? "situation__note" : undefined}>{children}</span>
    </div>
  );
}

function StatItem({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

/** The chasing team's win probability as a two-sided bar. Before the chase it says when it will start. */
function WinProbability({ view }: { view: MatchView }) {
  const { probability: p, sides, points, outcome } = view;
  if (p === null || !sides) {
    return (
      <div className="winprob winprob--pending">
        <span className="situation__label">Win probability</span>
        <span className="winprob__pending">Starts when the chase begins</span>
      </div>
    );
  }
  const previous = points.length >= 2 ? points[points.length - 2]!.probability : null;
  const delta = previous !== null ? Math.round((p - previous) * 100) : null;
  const change = outcome
    ? "Final · the chase is decided"
    : delta === null
      ? "Before the first ball of the chase"
      : delta === 0
        ? "No change since the last ball"
        : `${delta > 0 ? "+" : "−"}${Math.abs(delta)} pt${Math.abs(delta) === 1 ? "" : "s"} since the last ball`;
  return (
    <div className="winprob" aria-label={`Chance that ${sides.chasing} (chasing) win: ${formatProbability(p)}`}>
      <div className="winprob__head">
        <p className="winprob__team winprob__team--chase">
          <TeamBadge name={sides.chasing} side="chase" size="sm" />
          <span className="winprob__value">{formatProbability(p)}</span>
          <span className="winprob__caption">
            {teamAbbreviation(sides.chasing)} win · chasing
          </span>
        </p>
        <p className="winprob__change">{change}</p>
        <p className="winprob__team winprob__team--defend">
          <span className="winprob__caption">{teamAbbreviation(sides.battingFirst)} win</span>
          <span className="winprob__value winprob__value--minor">{formatProbability(1 - p)}</span>
          <TeamBadge name={sides.battingFirst} side="defend" size="sm" />
        </p>
      </div>
      <div className="winprob__bar" aria-hidden="true">
        {/* a side with no share draws nothing (no sliver or gap at 0% / 100%) */}
        {p > 0 && <div className="winprob__part winprob__part--chase" style={{ flexGrow: p }} />}
        {p < 1 && <div className="winprob__part winprob__part--defend" style={{ flexGrow: 1 - p }} />}
      </div>
    </div>
  );
}

/** A short spoken summary of the newest entry, for screen readers (polite live region). */
function announce(item: TimelineItem | undefined, view: MatchView): string {
  if (!item) return "";
  if (item.kind === "innings_break") return `Innings break. Target ${item.target}.`;
  if (item.kind === "chase_start") return "The chase begins.";
  const score = view.batting ? ` ${view.batting.team} ${view.batting.runs} for ${view.batting.wickets}.` : "";
  return `${item.label}: ${item.entry.event}.${score}${view.resultText ? ` ${view.resultText}.` : ""}`;
}
