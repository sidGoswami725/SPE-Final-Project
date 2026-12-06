import { describe, expect, it } from "vitest";
import type { ReplayTimeline, TimelineDelivery } from "../api/types";
import replayJson from "../test/replay-335994.json";
import { buildFrames, chaseStartPosition } from "./frames";

// A real backend response: GET /api/matches/335994/replay (Mumbai Indians v Deccan Chargers, 2008; a
// chase that was won). The source Cricsheet file is tracked in data/fixtures/cricsheet/.
const replay = replayJson as ReplayTimeline;
const frames = buildFrames(replay);
const timeline = replay.timeline;
const breakIndex = timeline.findIndex((e) => e.kind === "innings_break");
const deliveries = (innings: number) =>
  timeline.filter((e): e is TimelineDelivery => e.kind === "delivery" && e.innings === innings);

describe("buildFrames on a real timeline", () => {
  it("has one frame per position, starting before the first ball", () => {
    expect(frames).toHaveLength(timeline.length + 1);
    expect(frames.map((f) => f.position)).toEqual(frames.map((_, i) => i));
    expect(frames[0]).toMatchObject({ phase: "pre_match", entry: null, batting: null, probability: null });
    frames.slice(1).forEach((f, i) => expect(f.entry).toBe(timeline[i]));
  });

  it("first innings: scores follow the timeline, no chase state and no probability", () => {
    const first = frames.slice(1, breakIndex + 1);
    expect(first.every((f) => f.phase === "first_innings")).toBe(true);
    expect(first.every((f) => f.probability === null && f.chaseState === null && f.chasePoints.length === 0)).toBe(true);
    first.forEach((f) => {
      const e = f.entry as TimelineDelivery;
      expect(f.batting).toMatchObject({ team: e.batting_team, runs: e.score, wickets: e.wickets });
    });
  });

  it("legal balls ignore wides and no-balls", () => {
    for (const innings of [1, 2]) {
      const ds = deliveries(innings);
      const fs = frames.filter((f) => f.entry?.kind === "delivery" && f.entry.innings === innings);
      const illegal = ds.filter((d) => d.legal_ball_number === null).length;
      expect(illegal).toBeGreaterThan(0);
      expect(fs.at(-1)!.batting!.legalBalls).toBe(ds.filter((d) => d.legal_ball_number !== null).length);
      fs.forEach((f, i) => {
        if (i > 0 && (f.entry as TimelineDelivery).legal_ball_number === null) {
          expect(f.batting!.legalBalls).toBe(fs[i - 1]!.batting!.legalBalls);
        }
      });
    }
  });

  it("innings break: the target is known and the first innings is complete", () => {
    const f = frames[breakIndex + 1]!;
    expect(f.phase).toBe("innings_break");
    expect(f.target).toBe(replay.target);
    const last = deliveries(1).at(-1)!;
    expect(f.firstInnings).toMatchObject({ runs: last.score, wickets: last.wickets });
    expect(f.probability).toBeNull();
    expect(chaseStartPosition(replay)).toBe(breakIndex + 1);
  });

  it("chase start shows state 0 and the backend's first probability", () => {
    const f = frames[breakIndex + 2]!;
    const start = timeline[breakIndex + 1]!;
    expect(start.kind).toBe("chase_start");
    expect(f).toMatchObject({ phase: "chase", probability: start.win_probability, chaseState: start.state, lastDelivery: null });
    expect(f.batting).toMatchObject({ team: replay.chasing_team, runs: 0, wickets: 0, legalBalls: 0 });
    expect(f.chasePoints).toHaveLength(1);
  });

  it("chase probabilities are exactly the timeline's, in order, never recomputed", () => {
    const chaseEntries = timeline.slice(breakIndex + 1);
    const final = frames.at(-1)!;
    expect(final.chasePoints.map((p) => p.probability)).toEqual(chaseEntries.map((e) => e.win_probability));
    expect(final.chasePoints.map((p) => p.seq)).toEqual(chaseEntries.map((e) => e.seq));
    const xs = final.chasePoints.map((p) => p.legalBalls);
    expect(xs).toEqual([...xs].sort((a, b) => a - b));
    frames.slice(breakIndex + 2).forEach((f) => expect(f.probability).toBe(f.entry!.win_probability));
  });

  it("the deciding delivery finishes the match with its outcome and final state", () => {
    const final = frames.at(-1)!;
    const last = timeline.at(-1) as TimelineDelivery;
    expect(final).toMatchObject({ phase: "finished", outcome: "chase_won", probability: 1, chaseState: last.state });
    expect(last.state?.required_run_rate).toBeNull();
    expect(frames.slice(0, -1).every((f) => f.outcome === null && f.phase !== "finished")).toBe(true);
  });
});

describe("buildFrames edge cases", () => {
  const delivery = (seq: number, innings: number, extra: Partial<TimelineDelivery> = {}): TimelineDelivery => ({
    seq, kind: "delivery", innings, over: 0, ball_in_over: 1, legal_ball_number: seq, batting_team: innings === 1 ? "A" : "B",
    event: "1", batter: "x", bowler: "y", score: seq, wickets: 0, state: null, win_probability: null, outcome: null,
    delivery: { runs_batter: 1, runs_extras: 0, runs_total: 1, extras: {}, wickets: [] }, ...extra,
  });
  const state = { runs_remaining: 1, balls_remaining: 0, wickets_remaining: 10, current_run_rate: 6, required_run_rate: null };

  it("a chase lost on the last ball ends at probability 0 with outcome chase_lost", () => {
    const tl: ReplayTimeline = {
      match_id: "1", data_source: "historical", model_version: "m", chasing_team: "B", defending_team: "A", target: 3,
      timeline: [
        delivery(1, 1),
        { seq: 2, kind: "innings_break", innings: null, target: 3, state: null, win_probability: null },
        { seq: 3, kind: "chase_start", innings: 2, score: 0, wickets: 0, state: { ...state, runs_remaining: 3, balls_remaining: 1, required_run_rate: 18 }, win_probability: 0.2 },
        delivery(4, 2, { legal_ball_number: null, event: "wd", score: 1, state: { ...state, runs_remaining: 2, balls_remaining: 1, required_run_rate: 12 }, win_probability: 0.3 }),
        delivery(5, 2, { legal_ball_number: 1, score: 2, state, win_probability: 0, outcome: "chase_lost" }),
      ],
    };
    const fs = buildFrames(tl);
    expect(fs.at(-1)).toMatchObject({ phase: "finished", outcome: "chase_lost", probability: 0 });
    expect(fs.at(-1)!.chasePoints.map((p) => [p.legalBalls, p.probability])).toEqual([[0, 0.2], [0, 0.3], [1, 0]]);
    expect(fs[4]!.batting!.legalBalls).toBe(0); // the wide did not use up a ball
  });
});
