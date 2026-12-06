import { describe, expect, it } from "vitest";
import { errorMessage } from "../api/client";
import { describeExtras, formatDate, formatOvers, formatProbability, formatRate, formatResult } from "./format";

describe("format", () => {
  it("formats calendar dates without shifting the day", () => {
    expect(formatDate("2025-06-03")).toBe("3 Jun 2025");
    expect(formatDate("not-a-date")).toBe("not-a-date");
  });

  it("formats the recorded result", () => {
    expect(formatResult({ winner: "Punjab Kings", win_by: { wickets: 5 } })).toBe("Punjab Kings won by 5 wickets");
    expect(formatResult({ winner: "A", win_by: { runs: 1 } })).toBe("A won by 1 run");
    expect(formatResult({ winner: null, win_by: {} })).toBeNull();
  });

  it("formats overs from legal balls", () => {
    expect(formatOvers(0)).toBe("0.0");
    expect(formatOvers(15)).toBe("2.3");
    expect(formatOvers(120)).toBe("20.0");
  });

  it("formats rates and probabilities; 0% and 100% only when decided", () => {
    expect(formatRate(null)).toBe("—");
    expect(formatRate(9.5)).toBe("9.50");
    expect(formatProbability(1)).toBe("100%");
    expect(formatProbability(0)).toBe("0%");
    expect(formatProbability(0.4567)).toBe("46%");
    expect(formatProbability(0.004)).toBe("<1%");
    expect(formatProbability(0.996)).toBe(">99%");
  });

  it("describes extras", () => {
    expect(describeExtras({ noballs: 1, byes: 4 })).toEqual(["1 no-ball", "4 byes"]);
    expect(describeExtras({ wides: 5, penalty: 5 })).toEqual(["5 wides", "5 penalty"]);
    expect(describeExtras({})).toEqual([]);
  });
});

describe("API error messages", () => {
  it("reads FastAPI detail strings and validation lists", () => {
    expect(errorMessage(404, { detail: "match not found" })).toBe("match not found");
    expect(errorMessage(422, { detail: [{ msg: "a" }, { msg: "b" }] })).toBe("a; b");
    expect(errorMessage(503, null)).toBe("The service is temporarily unavailable");
    expect(errorMessage(500, {})).toBe("The server had a problem");
  });
});
