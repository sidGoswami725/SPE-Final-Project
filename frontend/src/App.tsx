import { useRef } from "react";
import { LiveMatchListPage } from "./components/live/LiveMatchListPage";
import { LivePage } from "./components/live/LivePage";
import { ErrorNotice } from "./components/Notice";
import { MatchListPage } from "./components/MatchListPage";
import { MatchOverviewPage } from "./components/MatchOverviewPage";
import { ReplayPage } from "./components/ReplayPage";
import { ConnectionStatus, StatusBar } from "./components/StatusBar";
import { useBackendStatus } from "./hooks/useBackendStatus";
import { routeHash, useHashRoute, type Route } from "./hooks/useHashRoute";

const LIVE_PAGES: ReadonlySet<Route["page"]> = new Set(["live_list", "live"]);

export function App() {
  const status = useBackendStatus();
  const route = useHashRoute();
  // "All matches" links return to the list as the user last filtered it.
  const listHref = useRef("#/");
  if (route.page === "list") listHref.current = routeHash(route);
  const live = LIVE_PAGES.has(route.page);

  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar__inner">
          <a className="brand" href="#/">
            <span className="brand__mark" aria-hidden="true" />
            <span className="brand__name">IPL Win Predictor</span>
          </a>
          <nav className="modes" aria-label="Mode">
            <a className="modes__tab" href={listHref.current} aria-current={!live && route.page !== "not_found" ? "page" : undefined}>
              Historical Replay
            </a>
            <a className="modes__tab" href="#/live" aria-current={live ? "page" : undefined}>
              Simulated Live
              <span className="modes__tag">2026</span>
            </a>
          </nav>
          <ConnectionStatus status={status} />
        </div>
      </header>
      <main className="app-main">
        {route.page === "list" && <MatchListPage season={route.season} team={route.team} />}
        {route.page === "match" && <MatchOverviewPage key={route.matchId} matchId={route.matchId} listHref={listHref.current} />}
        {route.page === "replay" && (
          // keyed by match: switching match discards the old playback state and its timer
          <ReplayPage key={route.matchId} matchId={route.matchId} listHref={listHref.current} />
        )}
        {route.page === "live_list" && <LiveMatchListPage />}
        {route.page === "live" && (
          // keyed by match: switching match disposes of the old session controller and its timer
          <LivePage key={route.matchId} matchId={route.matchId} />
        )}
        {route.page === "not_found" && (
          <ErrorNotice title="Page not found" error={new Error("This link does not match any page in the app.")}>
            <a className="button" href={listHref.current}>
              Back to all matches
            </a>
          </ErrorNotice>
        )}
      </main>
      <StatusBar status={status} />
    </div>
  );
}
