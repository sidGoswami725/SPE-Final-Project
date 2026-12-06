// What the dashboard shows after the first `position` timeline entries have been revealed.
// Everything is read from the timeline as the backend sent it: scores, wickets, chase states,
// probabilities and outcomes are never recomputed here. Frames are built once per timeline (O(n)).

import type { ChaseOutcome, ChaseState, ReplayTimeline, TimelineDelivery, TimelineEntry } from "../api/types";

export type Phase = "pre_match" | "first_innings" | "innings_break" | "chase" | "finished";

export interface InningsScore {
  team: string;
  runs: number;
  wickets: number;
  legalBalls: number; // legal balls bowled so far in the innings (from legal_ball_number)
}

export interface ChasePoint {
  seq: number;
  legalBalls: number; // x position: legal balls bowled in the chase so far
  probability: number; // P(chasing team wins), as sent by the backend
  score: number;
  wickets: number;
  event: string | null; // null for the chase start
  over: number | null;
  ballInOver: number | null;
}

export interface Frame {
  position: number;
  phase: Phase;
  entry: TimelineEntry | null; // the latest revealed entry
  batting: InningsScore | null; // the side currently batting
  firstInnings: InningsScore | null; // the first innings as it stands (complete from the break on)
  target: number | null; // known from the innings break on
  chaseState: ChaseState | null; // latest chase state
  probability: number | null; // latest chasing-team win probability; null before the chase starts
  lastDelivery: TimelineDelivery | null; // the latest revealed delivery
  outcome: ChaseOutcome | null; // set once the deciding delivery is revealed
  chasePoints: ChasePoint[]; // every chase probability revealed so far, in order (shared array prefix)
}

export function buildFrames(replay: ReplayTimeline): Frame[] {
  const frames: Frame[] = [];
  const points: ChasePoint[] = [];
  let frame: Frame = {
    position: 0,
    phase: "pre_match",
    entry: null,
    batting: null,
    firstInnings: null,
    target: null,
    chaseState: null,
    probability: null,
    lastDelivery: null,
    outcome: null,
    chasePoints: [],
  };
  frames.push(frame);
  // Legal balls bowled so far in each innings: the latest legal_ball_number (null on wides and no-balls).
  let firstLegalBalls = 0;
  let chaseLegalBalls = 0;

  replay.timeline.forEach((entry, i) => {
    const next: Frame = { ...frame, position: i + 1, entry };
    if (entry.kind === "delivery") {
      next.lastDelivery = entry;
      if (entry.innings === 1) {
        if (entry.legal_ball_number !== null) firstLegalBalls = entry.legal_ball_number;
        next.phase = "first_innings";
        next.batting = { team: entry.batting_team, runs: entry.score, wickets: entry.wickets, legalBalls: firstLegalBalls };
        next.firstInnings = next.batting;
      } else {
        if (entry.legal_ball_number !== null) chaseLegalBalls = entry.legal_ball_number;
        next.phase = entry.outcome ? "finished" : "chase";
        next.batting = { team: entry.batting_team, runs: entry.score, wickets: entry.wickets, legalBalls: chaseLegalBalls };
        if (entry.state) next.chaseState = entry.state;
        if (entry.win_probability !== null) next.probability = entry.win_probability;
        if (entry.outcome) next.outcome = entry.outcome;
        if (entry.win_probability !== null) {
          points.push({
            seq: entry.seq,
            legalBalls: chaseLegalBalls,
            probability: entry.win_probability,
            score: entry.score,
            wickets: entry.wickets,
            event: entry.event,
            over: entry.over,
            ballInOver: entry.ball_in_over,
          });
        }
      }
    } else if (entry.kind === "innings_break") {
      next.phase = "innings_break";
      next.target = entry.target;
    } else {
      // chase_start: state 0 of the chase, before its first ball
      next.phase = "chase";
      next.target = next.target ?? replay.target;
      next.batting = { team: replay.chasing_team, runs: entry.score, wickets: entry.wickets, legalBalls: 0 };
      next.chaseState = entry.state;
      next.probability = entry.win_probability;
      next.lastDelivery = null;
      chaseLegalBalls = 0;
      points.push({
        seq: entry.seq,
        legalBalls: 0,
        probability: entry.win_probability,
        score: entry.score,
        wickets: entry.wickets,
        event: null,
        over: null,
        ballInOver: null,
      });
    }
    next.chasePoints = points.slice();
    frames.push(next);
    frame = next;
  });
  return frames;
}

/** Position just after the innings break: the chase start is the next entry to be revealed. */
export function chaseStartPosition(replay: ReplayTimeline): number {
  const i = replay.timeline.findIndex((e) => e.kind === "innings_break");
  return i < 0 ? 0 : i + 1;
}
