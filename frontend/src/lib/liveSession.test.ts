import { describe, expect, it } from "vitest";
import type { LiveStepResponse } from "../api/types";
import { LIVE_BREAK, LIVE_END, live1527674 as live, liveAt, liveStateAt } from "../test/fixtures";
import { applyAdvance, fromStart, fromState, liveSides, liveView, type LiveData } from "./liveSession";

/** Start, then apply every captured advance in order. */
function playTo(position: number): LiveData {
  let data = fromStart(live.start)!;
  for (let p = 1; p <= position; p += 1) data = applyAdvance(data, liveAt(p))!;
  return data;
}

const RCB = "Royal Challengers Bengaluru";
const SRH = "Sunrisers Hyderabad";
const CHASE_START = LIVE_BREAK + 1;

describe("live session data", () => {
  it("accepts the start response with nothing revealed and keeps the cursor verbatim", () => {
    const data = fromStart(live.start)!;
    expect(data.entries).toEqual([]);
    expect(data.session.cursor).toBe(live.start.cursor);
    expect(data.session).not.toHaveProperty("entry");
  });

  it("rejects a start response that has already revealed something", () => {
    expect(fromStart(liveAt(1))).toBeNull();
  });

  it("appends exactly the next entry and takes the new cursor", () => {
    const one = applyAdvance(fromStart(live.start)!, liveAt(1))!;
    expect(one.entries).toEqual([liveAt(1).entry]);
    expect(one.session.cursor).toBe(liveAt(1).cursor);
    expect(one.session.position).toBe(1);
  });

  it("rejects responses that do not follow on: skipped, repeated, another session or another match", () => {
    const data = playTo(3);
    expect(applyAdvance(data, liveAt(5))).toBeNull(); // skipped one
    expect(applyAdvance(data, liveAt(3))).toBeNull(); // repeated
    expect(applyAdvance(data, { ...liveAt(4), session_id: "other" })).toBeNull();
    expect(applyAdvance(data, { ...liveAt(4), match_id: "1527675" })).toBeNull();
    expect(applyAdvance(data, { ...liveAt(4), entry: null } as LiveStepResponse)).toBeNull();
    expect(applyAdvance(data, liveAt(4))).not.toBeNull();
  });

  it("rebuilds from the state endpoint exactly what step-by-step play holds", () => {
    for (const position of [0, 1, LIVE_BREAK, CHASE_START, 156, LIVE_END]) {
      expect(fromState(liveStateAt(position))).toEqual(playTo(position));
    }
  });

  it("the synthesised state matches the one the server actually returned", () => {
    expect(liveStateAt(156)).toEqual(live.states["156"]);
  });

  it("rejects a state whose entries do not match its position", () => {
    const state = liveStateAt(10);
    expect(fromState({ ...state, entries: state.entries.slice(1) })).toBeNull();
    expect(fromState({ ...state, entries: [...state.entries].reverse() })).toBeNull();
  });

  it("learns the sides from the scoreboard, in both innings", () => {
    expect(liveSides(liveAt(0))).toBeNull();
    expect(liveSides(liveAt(1))).toEqual({ battingFirst: SRH, chasing: RCB });
    expect(liveSides(liveAt(CHASE_START))).toEqual({ battingFirst: SRH, chasing: RCB });
  });
});

describe("liveView (Simulated Live -> shared match view)", () => {
  const view = (position: number) => liveView(playTo(position), live.match);

  it("before the first ball: alphabetical teams, no sides, nothing revealed", () => {
    for (const v of [liveView(null, live.match), view(0)]) {
      expect(v).toMatchObject({ mode: "live", phase: "pre_match", sides: null, batting: null, target: null });
      expect(v).toMatchObject({ probability: null, resultText: null, points: [], items: [] });
      expect(v.teams).toEqual([RCB, SRH]);
    }
  });

  it("first innings: score from the server, no target and no probability", () => {
    const v = view(40);
    expect(v.phase).toBe("first_innings");
    expect(v.batting).toMatchObject({ team: SRH, runs: liveAt(40).scoreboard!.runs });
    expect(v).toMatchObject({ target: null, probability: null, firstInnings: null, points: [] });
    expect(v.items).toHaveLength(40);
  });

  it("innings break: the target appears, but no chase probability yet", () => {
    const v = view(LIVE_BREAK);
    expect(v.phase).toBe("innings_break");
    expect(v.target).toBe(liveAt(LIVE_BREAK).target);
    expect(v.firstInnings?.team).toBe(SRH);
    expect(v.probability).toBeNull();
    expect(v.points).toEqual([]);
  });

  it("chase: probability and the whole chase history come from the API predictions only", () => {
    const at = 180;
    const v = view(at);
    expect(v.phase).toBe("chase");
    expect(v.probability).toBe(liveAt(at).win_probability);
    const expected = live.steps.slice(CHASE_START - 1, at).map((s) => s.win_probability);
    expect(v.points.map((p) => p.probability)).toEqual(expected);
    expect(v.points[0]!.event).toBeNull(); // the chase start
    expect(v.chaseState).toEqual(liveAt(at).entry!.state); // the latest chase state the server sent
  });

  it("overs on the scoreboard equal the server's overs at every position (no irregular overs here)", () => {
    let data = fromStart(live.start)!;
    for (let p = 1; p <= LIVE_END; p += 1) {
      data = applyAdvance(data, liveAt(p))!;
      const v = liveView(data, live.match);
      expect(v.battingOvers, `position ${p}`).toBe(data.session.scoreboard!.overs);
      if (data.session.first_innings) expect(v.firstInningsOvers).toBe(data.session.first_innings.overs);
    }
  });

  it("finished: the result and the last probability, as the server sent them", () => {
    const v = view(LIVE_END);
    expect(v.phase).toBe("finished");
    expect(v.outcome).toBe("chase_won");
    expect(v.resultText).toContain(RCB);
    expect(v.resultText).toContain("6 wickets");
    expect(v.probability).toBe(liveAt(LIVE_END).win_probability);
  });

  it("never shows an entry the server has not sent", () => {
    for (const p of [1, 50, LIVE_BREAK, CHASE_START, 200]) {
      expect(view(p).items.map((i) => i.seq)).toEqual(Array.from({ length: p }, (_, i) => i + 1));
    }
  });
});
