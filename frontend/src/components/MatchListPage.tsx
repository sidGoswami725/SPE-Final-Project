import { useMemo, useState } from "react";
import { getMatches } from "../api/client";
import type { MatchList, MatchSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { navigate, routeHash } from "../hooks/useHashRoute";
import { formatDate, formatResult } from "../lib/format";
import { ErrorNotice, Loading } from "./Notice";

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
      <h1 id="matches-title" className="page-title">
        Choose a match
      </h1>
      <p className="muted intro">
        Every completed IPL chase from 2008 to 2025, replayed ball by ball from historical Cricsheet records.
      </p>

      <div className="filters" role="search">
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
          <button type="button" className="button button--link" onClick={() => setFilters({})}>
            Clear filters
          </button>
        )}
        {list.data && (
          <span className="filters__count muted" aria-live="polite">
            {list.data.count} {list.data.count === 1 ? "match" : "matches"}
          </span>
        )}
      </div>

      <p className="legend muted">
        <span className="team-swatch team-swatch--defend" aria-hidden="true" />
        Batted first
        <span className="team-swatch team-swatch--chase legend__gap" aria-hidden="true" />
        Chased
      </p>

      {list.status === "loading" && <Loading label="Loading matches…" />}
      {list.status === "error" && (
        <ErrorNotice title="Matches could not be loaded" error={list.error} onRetry={list.retry} />
      )}
      {list.status === "success" && list.data.count === 0 && (
        <div className="card notice">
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
          <ul className="match-grid">
            {list.data.matches.slice(0, visibleCount).map((m) => (
              <li key={m.match_id}>
                <MatchCard match={m} />
              </li>
            ))}
          </ul>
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
  const result = formatResult(match);
  return (
    <a className="match-card" href={routeHash({ page: "match", matchId: match.match_id })}>
      <span className="match-card__meta">
        {formatDate(match.date)} · Season {match.season}
      </span>
      <span className="match-card__teams">
        <span className="match-card__team">
          <span className="team-swatch team-swatch--defend" aria-hidden="true" />
          {match.defending_team}
        </span>
        <span className="match-card__vs">v</span>
        <span className="match-card__team">
          <span className="team-swatch team-swatch--chase" aria-hidden="true" />
          {match.chasing_team}
        </span>
      </span>
      <span className="match-card__venue">{match.venue}</span>
      <span className="match-card__footer">
        <span>
          Chase target <strong>{match.target}</strong>
        </span>
        {result && <span className="match-card__result">{result}</span>}
      </span>
    </a>
  );
}
