import { describe, expect, it } from "vitest";
import { match335994 as match, replay335994 as replay } from "../test/fixtures";
import { buildFrames, chaseStartPosition } from "./frames";
import { historicalView } from "./matchView";

const frames = buildFrames(replay);
const breakPos = chaseStartPosition(replay); // the break is the last entry revealed here
const view = (position: number) => historicalView(frames[position]!, replay, match);

describe("historicalView (Historical Replay -> shared match view)", () => {
  it("copies the frame: same phase, scores, chase state, probability and chase points", () => {
    for (const f of frames) {
      const v = historicalView(f, replay, match);
      expect(v.phase).toBe(f.phase);
      expect(v.chaseState).toBe(f.chaseState);
      expect(v.probability).toBe(f.probability);
      expect(v.points).toBe(f.chasePoints); // the same array: chart data is unchanged
      expect(v.items).toHaveLength(f.position); // only revealed entries
    }
  });

  it("knows both sides before the first ball (a historical match) but reveals nothing else", () => {
    const v = view(0);
    expect(v.sides).toEqual({ battingFirst: "Mumbai Indians", chasing: "Deccan Chargers" });
    expect(v).toMatchObject({ phase: "pre_match", batting: null, target: null, probability: null, resultText: null });
  });

  it("first innings: no target, no first-innings summary, no probability", () => {
    const v = view(40);
    expect(v.phase).toBe("first_innings");
    expect(v).toMatchObject({ target: null, firstInnings: null, probability: null, resultText: null });
    expect(v.points).toEqual([]);
  });

  it("innings break: the completed first innings is the score shown, with the target", () => {
    const v = view(breakPos);
    expect(v.phase).toBe("innings_break");
    expect(v.batting).toEqual(frames[breakPos]!.firstInnings);
    expect(v.target).toBe(155);
    expect(v.probability).toBeNull();
  });

  it("finished: the recorded result, only once the chase is decided", () => {
    const last = view(frames.length - 1);
    expect(last.phase).toBe("finished");
    expect(last.resultText).toBe("Deccan Chargers won by 10 wickets");
    expect(view(frames.length - 2).resultText).toBeNull();
  });

  it("scoreboard overs use the timeline's notation, also through the seven-ball over", () => {
    const k = replay.timeline.findIndex((e) => e.kind === "delivery" && e.innings === 2 && e.over === 10 && e.ball_in_over === 7);
    const v = view(k + 1);
    expect(v.items.at(-1)).toMatchObject({ kind: "delivery", label: "10.7" });
    expect(v.battingOvers).toBe("11.0");
    expect(v.batting!.legalBalls).toBe(67); // legal-ball count unchanged (chart x, balls remaining)
    expect(view(frames.length - 1).battingOvers).toBe("12.0");
    expect(view(breakPos)).toMatchObject({ battingOvers: "20.0", firstInningsOvers: "20.0" });
    expect(view(breakPos + 1)).toMatchObject({ battingOvers: "0.0", firstInningsOvers: "20.0" }); // chase start
    expect(view(40).firstInningsOvers).toBeNull(); // not shown before the break
  });

  it("does not trust a recorded margin that disagrees with the timeline's outcome", () => {
    const wrong = { ...match, winner: "Mumbai Indians", win_by: { runs: 3 } };
    expect(historicalView(frames.at(-1)!, replay, wrong).resultText).toBe("Deccan Chargers won");
  });
});
