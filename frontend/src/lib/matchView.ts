// One description of "the match as it stands", shared by Historical Replay and Simulated Live, so both
// modes render through the same components (MatchHeader, Scoreboard, ProbabilityChart, DeliveryTimeline).
// Each mode builds it from its own source: Historical Replay from a precomputed Frame (lib/frames.ts),
// Simulated Live from the server's session responses. Builders only copy and reshape; they compute no
// cricket values and add nothing that has not been revealed.

import type { ChaseOutcome, ChaseState, MatchDetail, ReplayTimeline } from "../api/types";
import { inningsOvers, timelineItems, type TimelineItem } from "./deliveries";
import { formatResult } from "./format";
import type { ChasePoint, Frame, InningsScore, Phase } from "./frames";

export type Mode = "historical" | "live";

export interface Sides {
  battingFirst: string;
  chasing: string;
}

export interface MatchView {
  mode: Mode;
  phase: Phase;
  teams: [string, string]; // display order while the batting order is unknown
  sides: Sides | null; // null until the batting order is revealed (Simulated Live, before the first ball)
  batting: InningsScore | null; // the side batting now (the first innings at the break)
  battingOvers: string; // overs of that innings, in the same notation as the ball-by-ball labels
  firstInnings: InningsScore | null; // shown from the innings break on
  firstInningsOvers: string | null;
  target: number | null;
  chaseState: ChaseState | null;
  probability: number | null; // P(chasing team wins), as sent by the backend
  points: ChasePoint[]; // revealed chase probabilities, in order
  outcome: ChaseOutcome | null;
  resultText: string | null; // set only when the chase is decided
  items: TimelineItem[]; // revealed entries for the ball-by-ball timeline
}

/** Historical Replay: the frame at the current playback position. Only entries up to it are used. */
export function historicalView(frame: Frame, replay: ReplayTimeline, match: MatchDetail): MatchView {
  const sides = { battingFirst: replay.defending_team, chasing: replay.chasing_team };
  const items = timelineItems(replay.timeline.slice(0, frame.position));
  const inChase = frame.phase === "chase" || frame.phase === "finished";
  return {
    mode: "historical",
    phase: frame.phase,
    teams: [sides.battingFirst, sides.chasing],
    sides,
    batting: frame.phase === "innings_break" ? frame.firstInnings : frame.batting,
    battingOvers: inningsOvers(items, inChase ? 2 : 1),
    firstInnings: frame.target !== null ? frame.firstInnings : null,
    firstInningsOvers: frame.target !== null ? inningsOvers(items, 1) : null,
    target: frame.target,
    chaseState: frame.chaseState,
    probability: frame.probability,
    points: frame.chasePoints,
    outcome: frame.outcome,
    resultText: frame.outcome ? historicalResult(frame.outcome, match) : null,
    items,
  };
}

/** The recorded margin when it agrees with the timeline's outcome (as the old result banner did). */
function historicalResult(outcome: ChaseOutcome, match: MatchDetail): string {
  const won = outcome === "chase_won";
  const recorded = formatResult(match);
  const consistent = (match.winner === match.chasing_team) === won;
  return consistent && recorded ? recorded : `${won ? match.chasing_team : match.defending_team} won`;
}
