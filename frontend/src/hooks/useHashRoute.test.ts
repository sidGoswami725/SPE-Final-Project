import { describe, expect, it } from "vitest";
import { parseHash, routeHash } from "./useHashRoute";

describe("hash routes", () => {
  it("parses the list with optional filters", () => {
    expect(parseHash("")).toEqual({ page: "list" });
    expect(parseHash("#/")).toEqual({ page: "list" });
    expect(parseHash("#/?season=2024&team=Gujarat%20Titans")).toEqual({ page: "list", season: 2024, team: "Gujarat Titans" });
    expect(parseHash("#/?season=abc")).toEqual({ page: "list" });
  });

  it("parses match and replay routes", () => {
    expect(parseHash("#/match/1473453")).toEqual({ page: "match", matchId: "1473453" });
    expect(parseHash("#/match/1473453/replay")).toEqual({ page: "replay", matchId: "1473453" });
  });

  it("reports anything else as not found", () => {
    expect(parseHash("#/match/abc/replay")).toEqual({ page: "not_found" });
    expect(parseHash("#/nowhere")).toEqual({ page: "not_found" });
  });

  it("round-trips", () => {
    for (const hash of ["#/", "#/?season=2024&team=Gujarat+Titans", "#/match/1/replay", "#/match/1"]) {
      expect(routeHash(parseHash(hash))).toBe(hash);
    }
  });
});

describe("Simulated Live routes", () => {
  it("parse the 2026 match list and one live match, separately from Historical Replay", () => {
    expect(parseHash("#/live")).toEqual({ page: "live_list" });
    expect(parseHash("#/live/")).toEqual({ page: "live_list" });
    expect(parseHash("#/live/1527674")).toEqual({ page: "live", matchId: "1527674" });
    expect(parseHash("#/match/1527674/replay")).toEqual({ page: "replay", matchId: "1527674" }); // unchanged
  });

  it("reject malformed live links", () => {
    expect(parseHash("#/live/abc")).toEqual({ page: "not_found" });
    expect(parseHash("#/live/1/replay")).toEqual({ page: "not_found" });
    expect(parseHash("#/lively")).toEqual({ page: "not_found" });
  });

  it("round-trip", () => {
    for (const hash of ["#/live", "#/live/1527674"]) expect(routeHash(parseHash(hash))).toBe(hash);
  });
});
