// Simulated Live session data: the latest server session plus every entry revealed so far, and the shared
// MatchView built from it.
//
// The server is the only source of match facts. Responses are accepted only when they follow on exactly from
// what is held (same session, next position, the entry for that position); anything else returns null and the
// caller recovers through the state endpoint. Nothing is predicted, filled in or reordered here, and the
// cursor is stored exactly as received.

import type { LiveMatch, LiveScoreboard, LiveSession, LiveStateResponse, LiveStepResponse, ReplayTimeline, TimelineEntry } from "../api/types";
import { inningsOvers, timelineItems } from "./deliveries";
import { formatResult } from "./format";
import { buildFrames, type InningsScore } from "./frames";
import type { MatchView, Sides } from "./matchView";

export interface LiveData {
  session: LiveSession;
  entries: TimelineEntry[]; // entries 1..position, in order
}

function sessionOf(response: LiveStepResponse | LiveStateResponse): LiveSession {
  const { entry: _entry, entries: _entries, ...session } = response as LiveStepResponse & Partial<LiveStateResponse>;
  return session;
}

/** A new session (position 0, nothing revealed), or null if the response is not one. */
export function fromStart(response: LiveStepResponse): LiveData | null {
  if (response.position !== 0 || response.entry !== null) return null;
  return { session: sessionOf(response), entries: [] };
}

/** The held data plus the next entry, or null if the response does not follow on from it. */
export function applyAdvance(data: LiveData, response: LiveStepResponse): LiveData | null {
  const { session } = data;
  const follows =
    response.session_id === session.session_id &&
    response.match_id === session.match_id &&
    response.position === session.position + 1 &&
    data.entries.length === session.position &&
    response.entry !== null &&
    response.entry.seq === response.position;
  if (!follows) return null;
  return { session: sessionOf(response), entries: [...data.entries, response.entry!] };
}

/** Everything revealed up to the cursor, or null if the entries do not match the position. */
export function fromState(response: LiveStateResponse): LiveData | null {
  const ok = response.entries.length === response.position && response.entries.every((e, i) => e.seq === i + 1);
  return ok ? { session: sessionOf(response), entries: response.entries.slice() } : null;
}

/** Who batted first and who is chasing, once the first ball has revealed it. */
export function liveSides(session: LiveSession): Sides | null {
  const board = session.scoreboard;
  if (!board) return null;
  if (board.innings === 1) return { battingFirst: board.batting_team, chasing: board.bowling_team };
  return { battingFirst: board.bowling_team, chasing: board.batting_team };
}

const score = (board: LiveScoreboard): InningsScore => ({
  team: board.batting_team,
  runs: board.runs,
  wickets: board.wickets,
  legalBalls: board.legal_balls,
});

/**
 * The shared match view for Simulated Live. Scores, target, probability, status and result come from the
 * server session; the chase history and latest chase state come from the revealed entries through the same
 * frame builder Historical Replay uses (lib/frames.ts), so both modes read entries identically.
 */
export function liveView(data: LiveData | null, match: LiveMatch): MatchView {
  const teams = [...match.teams].sort((a, b) => a.localeCompare(b)) as [string, string];
  if (!data || data.session.position === 0) {
    return {
      mode: "live",
      phase: "pre_match",
      teams,
      sides: null,
      batting: null,
      battingOvers: "0.0",
      firstInnings: null,
      firstInningsOvers: null,
      target: null,
      chaseState: null,
      probability: null,
      points: [],
      outcome: null,
      resultText: null,
      items: [],
    };
  }
  const { session, entries } = data;
  const sides = liveSides(session);
  // Only the revealed entries go in. chasing_team and target are read by buildFrames only at the chase start,
  // when both are already known.
  const revealed: ReplayTimeline = {
    match_id: session.match_id,
    data_source: "historical",
    model_version: session.model_version,
    chasing_team: sides?.chasing ?? "",
    defending_team: sides?.battingFirst ?? "",
    target: session.target ?? 0,
    timeline: entries,
  };
  const frame = buildFrames(revealed).at(-1)!;
  const items = timelineItems(entries);
  const board = session.scoreboard;
  return {
    mode: "live",
    phase: session.status,
    teams,
    sides,
    batting: board ? score(board) : null,
    battingOvers: inningsOvers(items, board?.innings ?? 1),
    firstInnings: session.first_innings ? score(session.first_innings) : null,
    firstInningsOvers: session.first_innings ? inningsOvers(items, 1) : null,
    target: session.target,
    chaseState: frame.chaseState,
    probability: session.win_probability,
    points: frame.chasePoints,
    outcome: session.result?.outcome ?? null,
    resultText: session.result ? formatResult(session.result) : null,
    items,
  };
}
