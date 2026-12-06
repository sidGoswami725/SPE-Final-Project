import { getMatch } from "../api/client";
import type { InningsSummary, MatchDetail } from "../api/types";
import { useApi } from "../hooks/useApi";
import { routeHash } from "../hooks/useHashRoute";
import { formatDate, formatResult } from "../lib/format";
import { ErrorNotice, Loading } from "./Notice";

export function MatchOverviewPage({ matchId, listHref }: { matchId: string; listHref: string }) {
  const match = useApi((signal) => getMatch(matchId, signal), matchId);

  return (
    <section aria-labelledby="overview-title">
      <a className="back-link" href={listHref}>
        ← All matches
      </a>
      {match.status === "loading" && <Loading label="Loading match…" />}
      {match.status === "error" && (
        <ErrorNotice title="This match could not be loaded" error={match.error} onRetry={match.retry}>
          <a className="button" href={listHref}>
            Back to all matches
          </a>
        </ErrorNotice>
      )}
      {match.status === "success" && <Overview match={match.data} />}
    </section>
  );
}

function Overview({ match }: { match: MatchDetail }) {
  const [first, second] = match.innings;
  const result = formatResult(match);
  return (
    <>
      <header className="match-head">
        <p className="match-head__meta muted">
          {formatDate(match.date)} · Season {match.season} · {match.venue}
          {match.city && !match.venue.includes(match.city) ? `, ${match.city}` : ""}
        </p>
        <h1 id="overview-title" className="match-head__title">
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
        {match.toss && (
          <p className="muted">
            {match.toss.winner} won the toss
            {match.toss.decision ? ` and chose to ${match.toss.decision === "field" ? "field" : "bat"}` : ""}.
          </p>
        )}
      </header>

      <div className="overview-grid">
        {first && <InningsCard innings={first} label="First innings" side="defend" />}
        {second && <InningsCard innings={second} label="Second innings (the chase)" side="chase" />}
        <div className="card overview-summary">
          <h2 className="card__title">Chase</h2>
          <p className="overview-summary__target">
            Target <strong>{match.target}</strong>
          </p>
          <p className="muted">
            {match.chasing_team} needed {match.target} runs from 20 overs.
          </p>
          {result && (
            <p className="overview-summary__result">
              <strong>Result:</strong> {result}
            </p>
          )}
        </div>
      </div>

      <div className="replay-cta card">
        <div>
          <h2 className="replay-cta__title">Watch the chase unfold</h2>
          <p className="muted">
            Replays this historical match delivery by delivery, with the model's estimate of{" "}
            {match.chasing_team}'s chance of winning after every ball.
          </p>
        </div>
        <a className="button button--primary replay-cta__button" href={routeHash({ page: "replay", matchId: match.match_id })}>
          ▶ Start simulated-live replay
        </a>
      </div>
    </>
  );
}

function InningsCard({ innings, label, side }: { innings: InningsSummary; label: string; side: "chase" | "defend" }) {
  return (
    <div className="card">
      <h2 className="card__title">{label}</h2>
      <p className="innings-card__team">
        <span className={`team-swatch team-swatch--${side}`} aria-hidden="true" />
        {innings.batting_team}
      </p>
      <p className="innings-card__score">
        {innings.runs}/{innings.wickets}
        <span className="innings-card__overs"> ({innings.overs} ov)</span>
      </p>
      <p className="muted">
        Extras {innings.extras} · {innings.deliveries} deliveries
      </p>
    </div>
  );
}
