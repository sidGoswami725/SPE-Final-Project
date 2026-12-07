import { useMemo, useState } from "react";
import { getMatches } from "../api/client";
import type { MatchList, MatchSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { navigate, routeHash } from "../hooks/useHashRoute";
import { formatResult } from "../lib/format";
import { groupByMonth } from "../lib/matchList";
import { teamAbbreviation } from "../lib/teams";
import { FixtureCard, FixtureGroup } from "./matches/FixtureCard";
import { ErrorNotice, Loading } from "./Notice";
import { PageHeader } from "./PageHeader";

const PAGE_SIZE = 48;

// The unfiltered list (≈1,100 summaries, no timelines) is loaded once per session: it provides the filter
// options and the default view. Filtered views ask the backend (GET /api/matches?season=&team=).
let allMatches: Promise<MatchList> | null = null;
function loadAllMatches(signal: AbortSignal): Promise<MatchList> {
  if (!allMatches) {
    allMatches = getMatches({});
    allMatches.catch(() => (allMatches = null)); // a failed load is retried next time
  }
  return abortable(allMatches, signal);
}

function abortable<T>(promise: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
    promise.then(resolve, reject);
  });
}

export function MatchListPage({ season, team }: { season?: number; team?: string }) {
  const all = useApi(loadAllMatches, "all");
  const filtered = season !== undefined || team !== undefined;
  const list = useApi(
    (signal) => (filtered ? getMatches({ season, team }, signal) : loadAllMatches(signal)),
    `${season ?? ""}|${team ?? ""}`,
  );
  const [shown, setShown] = useState({ key: "", count: PAGE_SIZE });
  const filterKey = `${season ?? ""}|${team ?? ""}`;
  const visibleCount = shown.key === filterKey ? shown.count : PAGE_SIZE;

  const options = useMemo(() => {
    const matches = all.data?.matches ?? [];
    return {
      seasons: [...new Set(matches.map((m) => m.season))].sort((a, b) => b - a),
      teams: [...new Set(matches.flatMap((m) => m.teams))].sort((a, b) => a.localeCompare(b)),
    };
  }, [all.data]);

  const setFilters = (next: { season?: number; team?: string }) =>
    navigate({ page: "list", ...next }, { replace: true });

  return (
    <section aria-labelledby="matches-title">
      <PageHeader eyebrow="Historical Replay · 2008–2025" title="Choose a match" id="matches-title">
        Every completed IPL chase from 2008 to 2025, replayed ball by ball from historical Cricsheet records, with
        the model's win probability after every ball of the chase.
      </PageHeader>

      <div className="toolbar" role="search">
        <label className="field">
          <span className="field__label">Season</span>
          <select
            value={season ?? ""}
            onChange={(e) => setFilters({ season: e.target.value ? Number(e.target.value) : undefined, team })}
            disabled={!all.data}
          >
            <option value="">All seasons</option>
            {options.seasons.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field__label">Team</span>
          <select
            value={team ?? ""}
            onChange={(e) => setFilters({ season, team: e.target.value || undefined })}
            disabled={!all.data}
          >
            <option value="">All teams</option>
            {options.teams.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        {filtered && (
          <button type="button" className="button button--link toolbar__clear" onClick={() => setFilters({})}>
            Clear filters
          </button>
        )}
        <div className="toolbar__meta">
          <p className="role-legend">
            <span className="legend-swatch legend-swatch--defend" aria-hidden="true" />
            Batted first
            <span className="legend-swatch legend-swatch--chase" aria-hidden="true" />
            Chased
          </p>
          {list.data && (
            <span className="toolbar__count" aria-live="polite">
              {list.data.count} {list.data.count === 1 ? "match" : "matches"}
            </span>
          )}
        </div>
      </div>

      {list.status === "loading" && <Loading label="Loading matches…" />}
      {list.status === "error" && (
        <ErrorNotice title="Matches could not be loaded" error={list.error} onRetry={list.retry} />
      )}
      {list.status === "success" && list.data.count === 0 && (
        <div className="notice">
          <p className="notice__title">No matches found</p>
          <p>
            {filtered
              ? "No replayable match fits these filters. Try another season or team."
              : "The server has no replayable matches loaded."}
          </p>
          {filtered && (
            <button type="button" className="button" onClick={() => setFilters({})}>
              Clear filters
            </button>
          )}
        </div>
      )}
      {list.status === "success" && list.data.count > 0 && (
        <>
          {groupByMonth(list.data.matches.slice(0, visibleCount)).map((group) => (
            <FixtureGroup key={group.key} label={group.label} count={group.items.length}>
              {group.items.map((m) => (
                <li key={m.match_id}>
                  <MatchCard match={m} />
                </li>
              ))}
            </FixtureGroup>
          ))}
          {visibleCount < list.data.matches.length && (
            <div className="more">
              <button
                type="button"
                className="button"
                onClick={() => setShown({ key: filterKey, count: visibleCount + PAGE_SIZE })}
              >
                Show more ({list.data.matches.length - visibleCount} left)
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function MatchCard({ match }: { match: MatchSummary }) {
  // the result with team abbreviations, so it fits one line; the full names are in the card above
  const result = formatResult({ winner: match.winner ? teamAbbreviation(match.winner) : null, win_by: match.win_by });
  return (
    <FixtureCard
      href={routeHash({ page: "match", matchId: match.match_id })}
      date={match.date}
      venue={match.venue}
      city={match.city}
      teams={match.teams}
      sides={{ battingFirst: match.defending_team, chasing: match.chasing_team }}
      footer={
        <>
          <span>
            Target <strong className="tabular">{match.target}</strong>
          </span>
          {result && <span className="fixture__result">{result}</span>}
        </>
      }
    />
  );
}
