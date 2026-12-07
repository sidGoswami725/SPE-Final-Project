import { getMatch } from "../api/client";
import type { InningsSummary, MatchDetail } from "../api/types";
import { useApi } from "../hooks/useApi";
import { routeHash } from "../hooks/useHashRoute";
import { formatResult } from "../lib/format";
import { Icon } from "./match/Icon";
import { MatchHeader } from "./match/MatchHeader";
import { TeamBadge } from "./match/Team";
import { ErrorNotice, Loading } from "./Notice";

export function MatchOverviewPage({ matchId, listHref }: { matchId: string; listHref: string }) {
  const match = useApi((signal) => getMatch(matchId, signal), matchId);

  return (
    <section className="match-page" aria-label="Match overview">
      <nav className="crumbs" aria-label="Breadcrumbs">
        <a className="crumbs__link" href={listHref}>
          <Icon name="back" size={16} />
          All matches
        </a>
      </nav>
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
  const result = formatResult(match);
  const sides = { battingFirst: match.defending_team, chasing: match.chasing_team };
  return (
    <>
      <MatchHeader teams={[sides.battingFirst, sides.chasing]} sides={sides} mode="historical" fixture={match}>
        {match.toss && (
          <p className="match-header__toss">
            {match.toss.winner} won the toss
            {match.toss.decision ? ` and chose to ${match.toss.decision === "field" ? "field" : "bat"}` : ""}.
          </p>
        )}
      </MatchHeader>

      <section className="scorecard" aria-label="Scorecard">
        <div className="scorecard__head">
          <h2 className="eyebrow">Scorecard</h2>
          <p className="scorecard__target">
            Target <strong className="tabular">{match.target}</strong>
          </p>
        </div>
        <table className="scorecard__table">
          <thead>
            <tr>
              <th scope="col">Team</th>
              <th scope="col" className="num">
                Score
              </th>
              <th scope="col" className="num">
                Overs
              </th>
              <th scope="col" className="scorecard__detail-col">
                Innings
              </th>
            </tr>
          </thead>
          <tbody>
            {match.innings.map((inn) => (
              <InningsRow key={inn.number} innings={inn} winner={match.winner} chasing={inn.batting_team === match.chasing_team} />
            ))}
          </tbody>
        </table>
        {result && <p className="scorecard__result">{result}</p>}
      </section>

      <section className="replay-cta" aria-labelledby="cta-title">
        <div>
          <p className="eyebrow">Historical Replay</p>
          <h2 id="cta-title" className="replay-cta__title">
            Watch the chase unfold, ball by ball
          </h2>
          <p className="replay-cta__text">
            Replays this match from the historical record, with the model's estimate of {match.chasing_team}'s chance
            of winning after every ball of the chase.
          </p>
        </div>
        <a className="button button--primary replay-cta__button" href={routeHash({ page: "replay", matchId: match.match_id })}>
          <Icon name="play" />
          Watch the Historical Replay
        </a>
      </section>
    </>
  );
}

function InningsRow({ innings, winner, chasing }: { innings: InningsSummary; winner: string | null; chasing: boolean }) {
  const won = winner === innings.batting_team;
  return (
    <tr className={won ? "scorecard__row--won" : undefined}>
      <th scope="row">
        <span className="scorecard__team">
          <TeamBadge name={innings.batting_team} side={chasing ? "chase" : "defend"} />
          <span className="scorecard__name">{innings.batting_team}</span>
          {won && <span className="scorecard__won">Won</span>}
        </span>
      </th>
      <td className="num scorecard__score">
        {innings.runs}/{innings.wickets}
      </td>
      <td className="num">{innings.overs}</td>
      <td className="scorecard__detail-col muted">
        {chasing ? "Chase" : "1st innings"} · extras {innings.extras}
      </td>
    </tr>
  );
}
