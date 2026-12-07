import { useMemo } from "react";
import { getMatch, getReplay } from "../api/client";
import type { MatchDetail, ReplayTimeline } from "../api/types";
import { useApi } from "../hooks/useApi";
import { routeHash } from "../hooks/useHashRoute";
import { usePlayback } from "../hooks/usePlayback";
import { buildFrames, chaseStartPosition, type Frame } from "../lib/frames";
import { historicalView } from "../lib/matchView";
import { DeliveryTimeline } from "./match/DeliveryTimeline";
import { Icon } from "./match/Icon";
import { MatchHeader } from "./match/MatchHeader";
import { Scoreboard } from "./match/Scoreboard";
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
    <section className="match-page" aria-label="Historical Replay">
      <nav className="crumbs" aria-label="Breadcrumbs">
        <a className="crumbs__link" href={listHref}>
          <Icon name="back" size={16} />
          All matches
        </a>
        <a className="crumbs__link" href={overviewHref}>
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
  const view = useMemo(() => historicalView(frame, replay, match), [frame, replay, match]);

  return (
    <>
      <MatchHeader teams={view.teams} sides={view.sides} mode="historical" fixture={match} active={playback.status === "playing"} />
      <Scoreboard view={view} />
      <div className="match-analysis">
        <ProbabilityChart
          points={view.points}
          chasingTeam={replay.chasing_team}
          battingFirst={replay.defending_team}
        />
        <DeliveryTimeline items={view.items} sides={view.sides} />
      </div>
      <PlaybackControls playback={playback} dispatch={dispatch} chaseStart={chaseStart} label={positionLabel(frame, view.battingOvers)} />
    </>
  );
}

/** What the playback position is, e.g. "Chase · 11.0 overs" (overs as on the scoreboard). */
export function positionLabel(frame: Frame, overs: string): string {
  switch (frame.phase) {
    case "pre_match":
      return "Ready to start";
    case "first_innings":
      return `1st innings · ${overs} overs`;
    case "innings_break":
      return "Innings break";
    case "chase":
      return frame.lastDelivery ? `Chase · ${overs} overs` : "Chase about to start";
    case "finished":
      return "Match complete";
  }
}
