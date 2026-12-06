import { useRef } from "react";
import { ErrorNotice } from "./components/Notice";
import { MatchListPage } from "./components/MatchListPage";
import { MatchOverviewPage } from "./components/MatchOverviewPage";
import { ReplayPage } from "./components/ReplayPage";
import { StatusBar } from "./components/StatusBar";
import { useBackendStatus } from "./hooks/useBackendStatus";
import { routeHash, useHashRoute } from "./hooks/useHashRoute";

export function App() {
  const status = useBackendStatus();
  const route = useHashRoute();
  // "All matches" links return to the list as the user last filtered it.
  const listHref = useRef("#/");
  if (route.page === "list") listHref.current = routeHash(route);

  return (
    <div className="app">
      <header className="app-header">
        <a className="brand" href="#/">
          <span className="brand__mark" aria-hidden="true">◆</span>
          IPL Win Predictor
        </a>
        <span className="brand__tagline">Historical chases replayed ball by ball</span>
      </header>
      <main className="app-main">
        {route.page === "list" && <MatchListPage season={route.season} team={route.team} />}
        {route.page === "match" && <MatchOverviewPage key={route.matchId} matchId={route.matchId} listHref={listHref.current} />}
        {route.page === "replay" && (
          // keyed by match: switching match discards the old playback state and its timer
          <ReplayPage key={route.matchId} matchId={route.matchId} listHref={listHref.current} />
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
