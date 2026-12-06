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
