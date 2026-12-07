import { describe, expect, it } from "vitest";
import { teamAbbreviation } from "./teams";

// Every team name the backend serves (GET /api/matches, seasons 2008-2025).
const SERVED = [
  "Chennai Super Kings",
  "Deccan Chargers",
  "Delhi Capitals",
  "Gujarat Lions",
  "Gujarat Titans",
  "Kochi Tuskers Kerala",
  "Kolkata Knight Riders",
  "Lucknow Super Giants",
  "Mumbai Indians",
  "Pune Warriors",
  "Punjab Kings",
  "Rajasthan Royals",
  "Rising Pune Supergiant",
  "Royal Challengers Bengaluru",
  "Sunrisers Hyderabad",
];

describe("teamAbbreviation", () => {
  it("gives every served team a distinct, conventional abbreviation", () => {
    const abbreviations = SERVED.map(teamAbbreviation);
    expect(new Set(abbreviations).size).toBe(SERVED.length);
    expect(teamAbbreviation("Mumbai Indians")).toBe("MI");
    expect(teamAbbreviation("Royal Challengers Bengaluru")).toBe("RCB");
    expect(teamAbbreviation("Punjab Kings")).toBe("PBKS");
    expect(teamAbbreviation("Deccan Chargers")).toBe("DCH"); // not "DC": that is Delhi Capitals
    expect(teamAbbreviation("Delhi Capitals")).toBe("DC");
  });

  it("falls back to initials (at most four) for a name it does not know", () => {
    expect(teamAbbreviation("Goa Sea Hawks")).toBe("GSH");
    expect(teamAbbreviation("A Very Long Franchise Name")).toBe("AVLF");
    expect(teamAbbreviation("")).toBe("?");
  });
});
