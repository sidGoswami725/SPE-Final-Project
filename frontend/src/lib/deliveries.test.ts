import { describe, expect, it } from "vitest";
import type { ReplayTimeline, TimelineDelivery, TimelineEntry } from "../api/types";
import replayJson from "../test/replay-335994.json";
import { formatOvers } from "./format";
import { chipText, currentOver, inningsOvers, isWicket, oversAfter, timelineItems, type DeliveryItem } from "./deliveries";

// A real backend timeline (Mumbai Indians v Deccan Chargers, 2008). Its chase has wides and no-balls, and one
// over (the 11th, over index 10) that the umpire let run to seven legal balls.
const replay = replayJson as ReplayTimeline;
const timeline = replay.timeline;
const items = timelineItems(timeline);
const deliveries = items.filter((i): i is DeliveryItem => i.kind === "delivery");
const find = (innings: number, over: number) => deliveries.filter((d) => d.innings === innings && d.entry.over === over);

describe("over.ball labels", () => {
  it("are the backend's over and ball_in_over, unchanged, for every delivery", () => {
    for (const d of deliveries) expect(d.label).toBe(`${d.entry.over}.${d.entry.ball_in_over}`);
    expect(deliveries[0]!.label).toBe("0.1");
  });

  it("give a wide or no-ball the number of the legal ball still to come, shared with that ball", () => {
    const over9 = find(2, 9).map((d) => [d.label, d.legal, d.entry.event]);
    expect(over9).toEqual([
      ["9.1", true, "1"],
      ["9.2", true, "6"],
      ["9.3", true, "6"],
      ["9.4", true, "1"],
      ["9.5", true, "1"],
      ["9.6", false, "wd"],
      ["9.6", true, "6"],
    ]);
  });

  it("show a seven-ball over as recorded (10.7), never rolled into the next over", () => {
    const over10 = find(2, 10);
    expect(over10.filter((d) => d.legal)).toHaveLength(7);
    expect(over10.at(-1)!.label).toBe("10.7");
    expect(find(2, 11)[0]!.label).toBe("11.1");
  });

  it("are not delivery counts: no over is numbered past its legal balls", () => {
    for (const d of deliveries) {
      const legalBefore = find(d.innings, d.entry.over).filter((x) => x.legal && x.seq < d.seq).length;
      expect(Number(d.label.split(".")[1])).toBe(legalBefore + 1);
    }
  });

  it("restart at 0.1 in the chase", () => {
    expect(find(2, 0)[0]!.label).toBe("0.1");
  });
});

describe("timelineItems", () => {
  it("has one item per revealed entry, in order, and nothing beyond what it is given", () => {
    expect(items.map((i) => i.seq)).toEqual(timeline.map((e) => e.seq));
    for (const k of [0, 1, 50, 125, 126, 127, timeline.length]) expect(timelineItems(timeline.slice(0, k))).toHaveLength(k);
  });

  it("marks the innings break with its target and the chase start with its probability", () => {
    const brk = items.find((i) => i.kind === "innings_break");
    const start = items.find((i) => i.kind === "chase_start");
    expect(brk).toMatchObject({ target: replay.target });
    expect(start).toMatchObject({ probability: (timeline.find((e) => e.kind === "chase_start") as { win_probability: number }).win_probability });
  });

  it("has no probability in the first innings, and chase changes relative to the previous chase probability", () => {
    expect(deliveries.filter((d) => d.innings === 1).every((d) => d.probability === null && d.probabilityChange === null)).toBe(true);
    const chase = deliveries.filter((d) => d.innings === 2);
    const start = items.find((i) => i.kind === "chase_start")!;
    expect(chase[0]!.probabilityChange).toBeCloseTo(chase[0]!.probability! - (start as { probability: number }).probability, 12);
    for (let i = 1; i < chase.length; i++) {
      expect(chase[i]!.probabilityChange).toBeCloseTo(chase[i]!.probability! - chase[i - 1]!.probability!, 12);
    }
  });

  it("counts dismissals as wickets but not retirements", () => {
    const base = timeline.find((e): e is TimelineDelivery => e.kind === "delivery")!;
    const withWicket = (kind: string): TimelineDelivery => ({
      ...base,
      delivery: { ...base.delivery, wickets: [{ kind, player_out: "X", fielders: [] }] },
    });
    expect(isWicket(withWicket("caught"))).toBe(true);
    expect(isWicket(withWicket("retired hurt"))).toBe(false);
    expect(isWicket(withWicket("retired not out"))).toBe(false);
    expect(isWicket(base)).toBe(false);
  });

  it("shows a dot ball as a dot and other events as the backend's label", () => {
    expect(chipText(deliveries.find((d) => d.entry.event === "0")!)).toBe("•");
    expect(chipText(deliveries.find((d) => d.entry.event === "wd")!)).toBe("wd");
  });
});

describe("currentOver", () => {
  it("is the latest delivery's over, extras included, and empty after a break or the chase start", () => {
    const upTo = (k: number) => currentOver(timelineItems(timeline.slice(0, k) as TimelineEntry[]));
    const nineSix = timeline.findIndex((e) => e.kind === "delivery" && e.innings === 2 && e.over === 9 && e.event === "6" && e.ball_in_over === 6);
    expect(upTo(nineSix + 1).map((d) => d.label)).toEqual(["9.1", "9.2", "9.3", "9.4", "9.5", "9.6", "9.6"]);
    const breakAt = timeline.findIndex((e) => e.kind === "innings_break");
    expect(upTo(breakAt + 1)).toEqual([]);
    expect(upTo(breakAt + 2)).toEqual([]);
    expect(upTo(0)).toEqual([]);
  });
});

describe("overs on the scoreboard (oversAfter / inningsOvers)", () => {
  it("follow the backend's over and ball_in_over at every boundary", () => {
    expect(oversAfter(0, 1, true)).toBe("0.1"); // first legal ball
    expect(oversAfter(0, 1, false)).toBe("0.0"); // a wide before the first legal ball
    expect(oversAfter(0, 5, true)).toBe("0.5");
    expect(oversAfter(0, 6, true)).toBe("1.0"); // sixth legal ball completes the over
    expect(oversAfter(9, 6, false)).toBe("9.5"); // a wide before the sixth ball adds no ball
    expect(oversAfter(10, 7, false)).toBe("11.0"); // a wide after six legal balls: the over is already complete
    expect(oversAfter(10, 7, true)).toBe("11.0"); // a seventh legal ball is still one over
    expect(oversAfter(19, 6, true)).toBe("20.0"); // end of a full innings
    expect(oversAfter(3, 5, true)).toBe("3.5"); // a five-ball over...
    expect(oversAfter(4, 1, true)).toBe("4.1"); // ...followed by the next over: no phantom ball
  });

  it("regression: the real seven-ball over (chase over 10 of match 335994) matches the timeline labels", () => {
    const at = (label: string, legal = true) => {
      const k = timeline.findIndex(
        (e) => e.kind === "delivery" && e.innings === 2 && `${e.over}.${e.ball_in_over}` === label && (e.legal_ball_number !== null) === legal,
      );
      return { overs: inningsOvers(timelineItems(timeline.slice(0, k + 1)), 2), legalBalls: (timeline[k] as TimelineDelivery).legal_ball_number };
    };
    expect(at("10.2")).toMatchObject({ overs: "10.2" });
    expect(at("10.3", false)).toMatchObject({ overs: "10.2" }); // the wide
    expect(at("10.3")).toMatchObject({ overs: "10.3" });
    expect(at("10.6")).toMatchObject({ overs: "11.0", legalBalls: 66 });
    expect(at("10.7")).toMatchObject({ overs: "11.0", legalBalls: 67 }); // legal-ball count would say 11.1
    expect(formatOvers(67)).toBe("11.1"); // (the old derivation, kept for the legal-ball calculations)
    expect(at("11.1")).toMatchObject({ overs: "11.1" });
    expect(at("11.6")).toMatchObject({ overs: "12.0", legalBalls: 73 }); // the winning ball: 12.0, not 12.1
  });

  it("agree with the latest timeline label whenever that ball is a legal ball inside an over", () => {
    for (let k = 1; k <= timeline.length; k++) {
      const revealed = timelineItems(timeline.slice(0, k));
      const last = revealed.at(-1)!;
      if (last.kind !== "delivery" || !last.legal) continue;
      const ball = last.entry.ball_in_over;
      const overs = inningsOvers(revealed, last.innings);
      expect(overs).toBe(ball < 6 ? last.label : `${last.entry.over + 1}.0`);
    }
  });

  it("are 0.0 before an innings' first ball and 20.0 after a full first innings", () => {
    expect(inningsOvers([], 1)).toBe("0.0");
    const breakAt = timeline.findIndex((e) => e.kind === "innings_break");
    const toBreak = timelineItems(timeline.slice(0, breakAt + 1));
    expect(inningsOvers(toBreak, 1)).toBe("20.0");
    expect(inningsOvers(toBreak, 2)).toBe("0.0");
  });

  it("handle a five-ball over without inventing a ball (synthetic)", () => {
    const base = timeline.find((e): e is TimelineDelivery => e.kind === "delivery")!;
    const ball = (over: number, b: number, n: number): TimelineDelivery => ({ ...base, seq: n, over, ball_in_over: b, legal_ball_number: n });
    const entries = [1, 2, 3, 4, 5].map((b) => ball(0, b, b)).concat([ball(1, 1, 6)]);
    expect(inningsOvers(timelineItems(entries.slice(0, 5)), 1)).toBe("0.5");
    expect(inningsOvers(timelineItems(entries), 1)).toBe("1.1"); // legal-ball count (6) would say 1.0
  });
});
