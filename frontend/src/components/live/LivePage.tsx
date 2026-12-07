import { useMemo } from "react";
import type { LiveMatch } from "../../api/types";
import { useApi } from "../../hooks/useApi";
import { useLiveSession } from "../../hooks/useLiveSession";
import type { LiveApi } from "../../api/live";
import type { LiveController, LiveControllerState } from "../../lib/liveController";
import { liveView } from "../../lib/liveSession";
import type { MatchView } from "../../lib/matchView";
import { DeliveryTimeline } from "../match/DeliveryTimeline";
import { Icon } from "../match/Icon";
import { MatchHeader } from "../match/MatchHeader";
import { Scoreboard } from "../match/Scoreboard";
import { ErrorNotice, Loading } from "../Notice";
import { ProbabilityChart } from "../ProbabilityChart";
import { LiveControls } from "./LiveControls";
import { loadLiveMatches } from "./liveMatches";
import { LiveSessionNotice } from "./LiveSessionNotice";

/** Simulated Live for one 2026 match. Only pre-match facts are loaded up front; every ball comes from the server. */
export function LivePage({ matchId }: { matchId: string }) {
  const list = useApi(loadLiveMatches, "live");
  const match = list.data?.matches.find((m) => m.match_id === matchId);
  return (
    <section className="match-page" aria-label="Simulated Live">
      <nav className="crumbs" aria-label="Breadcrumbs">
        <a className="crumbs__link" href="#/live">
          <Icon name="back" size={16} />
          All 2026 matches
        </a>
      </nav>
      {list.status === "loading" && <Loading label="Loading the match…" />}
      {list.status === "error" && (
        <ErrorNotice title="Simulated Live could not be loaded" error={list.error} onRetry={list.retry}>
          <a className="button" href="#/live">
            Back to 2026 matches
          </a>
        </ErrorNotice>
      )}
      {list.status === "success" && !match && (
        <div className="notice notice--error" role="alert">
          <p className="notice__title">Match not found</p>
          <p>This match is not in the Simulated Live set.</p>
          <a className="button" href="#/live">
            Back to 2026 matches
          </a>
        </div>
      )}
      {match && <LiveMatchView match={match} />}
    </section>
  );
}

export function LiveMatchView({ match, api }: { match: LiveMatch; api?: LiveApi }) {
  const [state, controller] = useLiveSession(match.match_id, api);
  const view = useMemo(() => liveView(state.data, match), [state.data, match]);
  return <LiveDashboard match={match} state={state} view={view} controller={controller} />;
}

/** The Simulated Live match view for one controller state (no effects: rendered as is in tests). */
export function LiveDashboard({
  match,
  state,
  view,
  controller,
}: {
  match: LiveMatch;
  state: LiveControllerState;
  view: MatchView;
  controller: LiveController;
}) {
  const restoring = state.request === "restore" && !state.data;
  return (
    <>
      <MatchHeader teams={view.teams} sides={view.sides} mode="live" fixture={match} active={state.playing} />
      {/* before the scoreboard, so a problem is seen first, also on phones above the pinned controls */}
      <LiveSessionNotice state={state} onRetry={() => controller.retry()} onRestart={() => controller.start()} />
      <Scoreboard view={view} />
      {restoring && <Loading label="Resuming your simulation…" />}
      {view.sides ? (
        <div className="match-analysis">
          <ProbabilityChart points={view.points} chasingTeam={view.sides.chasing} battingFirst={view.sides.battingFirst} />
          <DeliveryTimeline items={view.items} sides={view.sides} />
        </div>
      ) : (
        !restoring && <LiveIntro started={!!state.data} />
      )}
      <LiveControls state={state} controller={controller} view={view} />
    </>
  );
}

function LiveIntro({ started }: { started: boolean }) {
  return (
    <section className="panel live-intro" aria-labelledby="live-intro-title">
      <h2 id="live-intro-title" className="live-intro__title">
        {started ? "Ready for the first ball" : "How Simulated Live works"}
      </h2>
      <ol className="live-intro__steps">
        <li>
          <strong>One ball at a time.</strong> Each ball is requested from the server when you press Play or Next
          ball. Nothing later in the match is loaded in advance.
        </li>
        <li>
          <strong>Revealed as it happens.</strong> The batting order appears with the first ball, the target at the
          innings break, and the win probability from the start of the chase.
        </li>
        <li>
          <strong>A completed 2026 match.</strong> Played back as if live from historical records; it is not a live
          feed. Playback pauses at the innings break.
        </li>
      </ol>
    </section>
  );
}
