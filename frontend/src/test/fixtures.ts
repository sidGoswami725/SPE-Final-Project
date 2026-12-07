// Shared test data: the real replay fixture and the match details that go with it.

import type { MatchDetail, ReplayTimeline } from "../api/types";
import replayJson from "./replay-335994.json";

export const replay335994 = replayJson as ReplayTimeline;

/** GET /api/matches/335994, as the backend serves it (only the fields the UI reads are relied on). */
export const match335994: MatchDetail = {
  match_id: "335994",
  date: "2008-04-27",
  dates: ["2008-04-27"],
  season: 2008,
  season_label: "2007/08",
  teams: ["Mumbai Indians", "Deccan Chargers"],
  venue: "Dr DY Patil Sports Academy",
  city: "Navi Mumbai",
  winner: "Deccan Chargers",
  win_by: { wickets: 10 },
  target: 155,
  chasing_team: "Deccan Chargers",
  defending_team: "Mumbai Indians",
  toss: { winner: "Deccan Chargers", decision: "field" },
  result: "Deccan Chargers won by 10 wickets",
  innings: [],
};

// ---------------------------------------------------------------------------------------------------------
// Simulated Live: real M8.3 responses for match 1527674 (RCB v SRH, 2026-03-28), captured from the backend.
// ---------------------------------------------------------------------------------------------------------

import type { LiveMatch, LiveMatchList, LiveStateResponse, LiveStepResponse } from "../api/types";
import liveJson from "./live-1527674.json";

interface LiveCapture {
  match: LiveMatch;
  list: LiveMatchList;
  start: LiveStepResponse;
  steps: LiveStepResponse[]; // advance responses: steps[i] has position i + 1
  states: Record<string, LiveStateResponse>;
  errors: Record<string, { status: number; body: { detail: unknown } }>;
}

export const live1527674 = liveJson as unknown as LiveCapture;

/** The captured response at a position: 0 is the start, n the n-th advance. */
export const liveAt = (position: number): LiveStepResponse =>
  position === 0 ? live1527674.start : live1527674.steps[position - 1]!;

/** The state endpoint's answer for a cursor at a position, built from the captured advances. */
export function liveStateAt(position: number): LiveStateResponse {
  const { entry: _entry, ...session } = liveAt(position);
  return { ...session, entries: live1527674.steps.slice(0, position).map((s) => s.entry!) };
}

export const LIVE_BREAK = live1527674.steps.findIndex((s) => s.status === "innings_break") + 1; // 125
export const LIVE_END = live1527674.steps.length; // 227
