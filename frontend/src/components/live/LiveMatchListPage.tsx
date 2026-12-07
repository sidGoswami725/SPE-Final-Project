import type { LiveMatch, LiveMatchList } from "../../api/types";
import { useApi, type ApiState } from "../../hooks/useApi";
import { routeHash } from "../../hooks/useHashRoute";
import { storageKey } from "../../lib/liveController";
import { groupByMonth } from "../../lib/matchList";
import { Icon } from "../match/Icon";
import { FixtureCard, FixtureGroup } from "../matches/FixtureCard";
import { ErrorNotice, Loading } from "../Notice";
import { PageHeader } from "../PageHeader";
import { loadLiveMatches } from "./liveMatches";
import { LiveDisclaimer } from "./LiveDisclaimer";

/** Simulated Live: choose a completed 2026 match. Only pre-match facts are listed, never a result. */
export function LiveMatchListPage() {
  return <LiveMatchListView list={useApi(loadLiveMatches, "live")} />;
}

export function LiveMatchListView({ list }: { list: ApiState<LiveMatchList> & { retry: () => void } }) {
  return (
    <section aria-labelledby="live-title">
      <PageHeader eyebrow="Simulated Live · 2026" title="Choose a 2026 match" id="live-title">
        Watch a completed 2026 match unfold as if it were live. The server reveals one ball at a time, and the
        result stays hidden until the last ball.
      </PageHeader>
      <LiveDisclaimer />

      {list.status === "loading" && <Loading label="Loading 2026 matches…" />}
      {list.status === "error" && (
        <ErrorNotice title="2026 matches could not be loaded" error={list.error} onRetry={list.retry} />
      )}
      {list.status === "success" && list.data.count === 0 && (
        <div className="notice">
          <p className="notice__title">No 2026 matches available</p>
          <p>The server has no matches loaded for Simulated Live.</p>
        </div>
      )}
      {list.status === "success" && list.data.count > 0 && (
        <>
          <div className="toolbar toolbar--plain">
            <p className="toolbar__note">
              Batting order, target and win probability are revealed during the simulation.
            </p>
            <div className="toolbar__meta">
              <span className="toolbar__count">
                {list.data.count} {list.data.count === 1 ? "match" : "matches"}
              </span>
            </div>
          </div>
          {groupByMonth(list.data.matches).map((group) => (
            <FixtureGroup key={group.key} label={group.label} count={group.items.length}>
              {group.items.map((m) => (
                <li key={m.match_id}>
                  <LiveFixture match={m} />
                </li>
              ))}
            </FixtureGroup>
          ))}
        </>
      )}
    </section>
  );
}

function hasStoredSession(matchId: string): boolean {
  try {
    return window.sessionStorage.getItem(storageKey(matchId)) !== null;
  } catch {
    return false;
  }
}

export function LiveFixture({ match }: { match: LiveMatch }) {
  const resume = typeof window !== "undefined" && hasStoredSession(match.match_id);
  return (
    <FixtureCard
      href={routeHash({ page: "live", matchId: match.match_id })}
      date={match.date}
      venue={match.venue}
      city={match.city}
      teams={match.teams as [string, string]}
      sides={null}
      footer={
        <>
          <span className="fixture__action">
            <Icon name="play" size={14} />
            {resume ? "Resume simulation" : "Start simulation"}
          </span>
          <span className="fixture__result">Result hidden</span>
        </>
      }
    />
  );
}
