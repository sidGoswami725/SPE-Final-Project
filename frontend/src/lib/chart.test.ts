import { describe, expect, it } from "vitest";
import type { ChasePoint } from "./frames";
import { domainBalls, nearestPointIndex } from "./chart";

const pt = (seq: number, legalBalls: number, probability = 0.5): ChasePoint => ({
  seq, legalBalls, probability, score: 0, wickets: 0, event: null, over: null, ballInOver: null,
});

describe("chart helpers", () => {
  it("uses a full 20-over domain however much of the chase is revealed", () => {
    expect(domainBalls([])).toBe(120);
    expect(domainBalls([pt(1, 0), pt(2, 37)])).toBe(120);
    expect(domainBalls([pt(1, 125)])).toBe(125);
  });

  it("snaps to the nearest point; a wide shares its position and wins the tie", () => {
    const points = [pt(1, 0), pt(2, 1), pt(3, 1), pt(4, 2), pt(5, 6)];
    expect(nearestPointIndex([], 3)).toBe(-1);
    expect(nearestPointIndex(points, -5)).toBe(0);
    expect(nearestPointIndex(points, 1.2)).toBe(2);
    expect(nearestPointIndex(points, 3.9)).toBe(3);
    expect(nearestPointIndex(points, 4.1)).toBe(4);
    expect(nearestPointIndex(points, 99)).toBe(4);
  });
});
