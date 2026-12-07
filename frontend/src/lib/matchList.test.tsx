import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { FixtureCard } from "../components/matches/FixtureCard";
import { dateParts, groupByMonth } from "./matchList";

describe("dateParts", () => {
  it("splits a calendar date without shifting the day", () => {
    expect(dateParts("2025-06-03")).toEqual({ day: "3", month: "Jun" });
    expect(dateParts("2008-04-27")).toEqual({ day: "27", month: "Apr" });
    expect(dateParts("not a date")).toEqual({ day: "", month: "not a date" });
  });
});

describe("groupByMonth", () => {
  it("groups consecutive matches by month, keeping the backend's order", () => {
    const matches = [{ date: "2025-06-03" }, { date: "2025-06-01" }, { date: "2025-05-30" }, { date: "2024-05-26" }];
    const groups = groupByMonth(matches);
    expect(groups.map((g) => [g.key, g.label, g.items.length])).toEqual([
      ["2025-06", "June 2025", 2],
      ["2025-05", "May 2025", 1],
      ["2024-05", "May 2024", 1],
    ]);
    expect(groups.flatMap((g) => g.items)).toEqual(matches);
    expect(groupByMonth([])).toEqual([]);
  });
});

describe("FixtureCard", () => {
  const base = { href: "#/x", date: "2025-06-03", venue: "Narendra Modi Stadium", city: "Ahmedabad", footer: "Target 191" };

  it("historical: batting first, then chasing, in role colours", () => {
    const out = renderToStaticMarkup(
      <FixtureCard {...base} teams={["Punjab Kings", "Royal Challengers Bengaluru"]} sides={{ battingFirst: "Royal Challengers Bengaluru", chasing: "Punjab Kings" }} />,
    );
    expect(out.indexOf("Royal Challengers Bengaluru")).toBeLessThan(out.indexOf("Punjab Kings"));
    expect(out).toContain("team-badge--defend");
    expect(out).toContain("team-badge--chase");
    expect(out).toContain("Narendra Modi Stadium, Ahmedabad");
  });

  it("before the batting order is known: alphabetical and neutral, so the card reveals nothing", () => {
    const out = renderToStaticMarkup(<FixtureCard {...base} teams={["Punjab Kings", "Royal Challengers Bengaluru"]} sides={null} />);
    expect(out.indexOf("Punjab Kings")).toBeLessThan(out.indexOf("Royal Challengers Bengaluru"));
    expect(out).not.toMatch(/team-badge--(chase|defend)/);
  });
});
