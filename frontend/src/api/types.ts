// Response shapes of the FastAPI backend (backend/app/schemas.py, backend/README.md).

export interface Health {
  status: "ok" | "unavailable";
  model_loaded: boolean;
  model_version: string | null;
  feature_version: number;
  model_error: string | null;
  matches_loaded: number;
  data_error: string | null;
}

export interface Version {
  git_commit: string | null;
  build_time: string | null;
  model_version: string | null;
  feature_version: number;
}

export interface MatchSummary {
  match_id: string;
  date: string; // YYYY-MM-DD
  season: number;
  teams: [string, string];
  venue: string;
  city: string | null;
  winner: string | null;
  win_by: { runs?: number; wickets?: number };
  target: number;
  chasing_team: string;
  defending_team: string;
}

export interface MatchList {
  count: number;
  matches: MatchSummary[];
}

export interface InningsSummary {
  number: number;
  batting_team: string;
  bowling_team: string;
  runs: number;
  wickets: number;
  overs: string;
  legal_balls: number;
  deliveries: number;
  extras: number;
  target: number | null;
}

export interface MatchDetail extends MatchSummary {
  dates: string[];
  season_label: string;
  toss: { winner: string; decision: string | null } | null;
  result: string;
  innings: InningsSummary[];
}

export type ChaseOutcome = "chase_won" | "chase_lost";

export interface ChaseState {
  runs_remaining: number;
  balls_remaining: number;
  wickets_remaining: number;
  current_run_rate: number;
  required_run_rate: number | null; // null once the chase is decided
}

export interface WicketEntry {
  kind: string;
  player_out: string;
  fielders: string[];
}

export interface DeliveryData {
  runs_batter: number;
  runs_extras: number;
  runs_total: number;
  extras: Record<string, number>; // e.g. {"noballs": 1, "byes": 4}
  wickets: WicketEntry[]; // every wicket entry, retired hurt included
}

export interface TimelineDelivery {
  seq: number;
  kind: "delivery";
  innings: number;
  over: number; // 0-based
  ball_in_over: number;
  legal_ball_number: number | null; // null for wides and no-balls
  batting_team: string;
  event: string; // display label only
  batter: string;
  bowler: string;
  score: number; // batting side's runs after this delivery
  wickets: number; // batting side's wickets fallen after this delivery
  state: ChaseState | null; // null in the first innings
  win_probability: number | null; // P(chasing team wins); null in the first innings
  outcome: ChaseOutcome | null; // set on the deciding delivery only
  delivery: DeliveryData;
}

export interface InningsBreak {
  seq: number;
  kind: "innings_break";
  innings: null;
  target: number;
  state: null;
  win_probability: null;
}

export interface ChaseStart {
  seq: number;
  kind: "chase_start";
  innings: 2;
  score: number;
  wickets: number;
  state: ChaseState;
  win_probability: number;
}

export type TimelineEntry = TimelineDelivery | InningsBreak | ChaseStart;

export interface ReplayTimeline {
  match_id: string;
  data_source: "historical";
  model_version: string;
  chasing_team: string;
  defending_team: string;
  target: number;
  timeline: TimelineEntry[];
}

export interface PredictRequest {
  runs_remaining: number;
  balls_remaining: number;
  wickets_remaining: number;
  current_run_rate: number;
  required_run_rate: number | null;
  batting_team: string;
  bowling_team: string;
  venue: string;
  season: number;
}

export interface PredictResponse {
  win_probability: number;
  model_version: string;
  feature_version: number;
  terminal: boolean;
  outcome: ChaseOutcome | null;
}

// ---------------------------------------------------------------------------------------------------------
// Simulated Live (backend/app/schemas_live.py). A 2026 match revealed one entry at a time; nothing after the
// current position is ever sent. `cursor` is an opaque signed token: send it back unchanged, never parse it.
// ---------------------------------------------------------------------------------------------------------

export type LiveStatus = "pre_match" | "first_innings" | "innings_break" | "chase" | "finished";

/** Pre-match facts only; `teams` is alphabetical, so the list does not reveal who batted first. */
export interface LiveMatch {
  match_id: string;
  date: string; // YYYY-MM-DD
  season: number;
  venue: string;
  city: string | null;
  teams: string[];
}

export interface LiveMatchList {
  data_source: "simulated_live";
  count: number;
  model_version: string | null; // null when the model is not loaded
  dataset_checksum: string;
  matches: LiveMatch[];
}

export interface LiveScoreboard {
  innings: number;
  batting_team: string;
  bowling_team: string;
  runs: number;
  wickets: number;
  legal_balls: number;
  overs: string;
}

export interface LiveResult {
  outcome: ChaseOutcome;
  winner: string;
  win_by: Record<string, number>; // {"runs": n} or {"wickets": n}
}

export interface LiveSession {
  session_id: string;
  match_id: string;
  data_source: "simulated_live";
  model_version: string;
  teams: string[]; // alphabetical
  position: number; // entries revealed so far; 0 before the first ball
  status: LiveStatus;
  cursor: string; // opaque: the next request sends it back exactly as received
  expires_at: string; // ISO datetime, fixed when the session started
  scoreboard: LiveScoreboard | null; // the innings in progress (the first, until the chase starts)
  first_innings: LiveScoreboard | null; // from the innings break
  target: number | null; // from the innings break
  win_probability: number | null; // P(chasing team wins), from the chase start
  probability_source: "model" | "terminal" | null;
  result: LiveResult | null; // only when finished
}

/** Start (entry null) and advance (the one newly revealed entry). */
export interface LiveStepResponse extends LiveSession {
  entry: TimelineEntry | null;
}

/** Every entry revealed so far, in order (for a page reload). */
export interface LiveStateResponse extends LiveSession {
  entries: TimelineEntry[];
}
