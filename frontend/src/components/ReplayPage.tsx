import { useMemo } from "react";
import { getMatch, getReplay } from "../api/client";
import type { MatchDetail, ReplayTimeline } from "../api/types";
import { useApi } from "../hooks/useApi";
import { routeHash } from "../hooks/useHashRoute";
import { usePlayback } from "../hooks/usePlayback";
import { buildFrames, chaseStartPosition, type Frame } from "../lib/frames";
import { formatOvers } from "../lib/format";
import {
  ChaseCard,
  DeliveryCard,
  InningsBreakBanner,
  ProbabilityCard,
  ReplayHeader,
  ResultBanner,
  ScoreCard,
} from "./Dashboard";
import { ErrorNotice, Loading } from "./Notice";
import { PlaybackControls } from "./PlaybackControls";
import { ProbabilityChart } from "./ProbabilityChart";

/** Loads the match and its complete timeline once; playback then runs entirely in the browser. */
export function ReplayPage({ matchId, listHref }: { matchId: string; listHref: string }) {
  const data = useApi(
    (signal) => Promise.all([getMatch(matchId, signal), getReplay(matchId, signal)]),
    matchId,
  );
  const overviewHref = routeHash({ page: "match", matchId });

  return (
    <section aria-label="Simulated-live replay">
      <nav className="crumbs">
        <a className="back-link" href={listHref}>
          ← All matches
        </a>
        <a className="back-link" href={overviewHref}>
          Match overview
        </a>
      </nav>
      {data.status === "loading" && <Loading label="Loading the ball-by-ball timeline…" />}
      {data.status === "error" && (
        <ErrorNotice title="The replay could not be loaded" error={data.error} onRetry={data.retry}>
          <a className="button" href={listHref}>
            Back to all matches
          </a>
        </ErrorNotice>
      )}
      {data.status === "success" && <Replay match={data.data[0]} replay={data.data[1]} />}
    </section>
  );
}

function Replay({ match, replay }: { match: MatchDetail; replay: ReplayTimeline }) {
  const frames = useMemo(() => buildFrames(replay), [replay]);
  const [playback, dispatch] = usePlayback(replay.timeline.length);
  const frame = frames[playback.position] ?? frames[0]!;
  const chaseStart = chaseStartPosition(replay);

  return (
    <>
      <ReplayHeader match={match} playing={playback.status === "playing"} />
      <PlaybackControls playback={playback} dispatch={dispatch} chaseStart={chaseStart} label={positionLabel(frame)} />
      {frame.phase === "innings_break" && <InningsBreakBanner frame={frame} replay={replay} />}
      {frame.phase === "finished" && <ResultBanner frame={frame} match={match} />}
      <div className="dashboard">
        <ScoreCard frame={frame} replay={replay} />
        <ProbabilityCard frame={frame} replay={replay} />
        <ChaseCard frame={frame} replay={replay} />
        <DeliveryCard delivery={frame.lastDelivery} />
      </div>
      <ProbabilityChart points={frame.chasePoints} chasingTeam={replay.chasing_team} />
    </>
  );
}

export function positionLabel(frame: Frame): string {
  switch (frame.phase) {
    case "pre_match":
      return "Ready to start";
    case "first_innings":
      return `1st innings · ${formatOvers(frame.batting?.legalBalls ?? 0)} overs`;
    case "innings_break":
      return "Innings break";
    case "chase":
      return frame.lastDelivery
        ? `Chase · ${formatOvers(frame.batting?.legalBalls ?? 0)} overs`
        : "Chase about to start";
    case "finished":
      return "Match complete";
  }
}
