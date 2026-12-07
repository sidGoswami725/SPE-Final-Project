import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { buildFrames, chaseStartPosition } from "../../lib/frames";
import { formatProbability } from "../../lib/format";
import { historicalView, type MatchView } from "../../lib/matchView";
import { initialPlayback, playbackReducer } from "../../lib/playback";
import { match335994 as match, replay335994 as replay } from "../../test/fixtures";
import { PlaybackControls } from "../PlaybackControls";
import { ProbabilityChart } from "../ProbabilityChart";
import { DeliveryTimeline } from "./DeliveryTimeline";
import { MatchHeader } from "./MatchHeader";
import { ModeBadge } from "./ModeBadge";
import { Scoreboard } from "./Scoreboard";

// Static rendering (react-dom/server, no DOM library): what each shared component shows in each phase.
const frames = buildFrames(replay);
const breakPos = chaseStartPosition(replay);
const view = (position: number) => historicalView(frames[position]!, replay, match);
const html = (el: React.ReactElement) => renderToStaticMarkup(el);
const text = (el: React.ReactElement) =>
  html(el)
    .replace(/<[^>]+>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();

/** Position just after the delivery (innings, over, ball_in_over) that is a legal ball. */
const timelineIndex = (innings: number, over: number, ball: number) =>
  replay.timeline.findIndex(
    (e) => e.kind === "delivery" && e.innings === innings && e.over === over && e.ball_in_over === ball && e.legal_ball_number !== null,
  );

/** A Simulated Live view before the first ball: teams in alphabetical order, batting order unknown. */
const livePreMatch: MatchView = {
  mode: "live",
  phase: "pre_match",
  teams: ["Royal Challengers Bengaluru", "Sunrisers Hyderabad"],
  sides: null,
  batting: null,
  battingOvers: "0.0",
  firstInnings: null,
  firstInningsOvers: null,
  target: null,
  chaseState: null,
  probability: null,
  points: [],
  outcome: null,
  resultText: null,
  items: [],
};

describe("Scoreboard", () => {
  it("first innings: score and overs, no target and no probability", () => {
    const t = text(<Scoreboard view={view(40)} />);
    const f = frames[40]!;
    expect(t).toContain("1st innings");
    expect(t).toContain(`${f.batting!.runs} / ${f.batting!.wickets}`);
    expect(t).toContain("Set at the innings break");
    expect(t).toContain("Starts when the chase begins");
    expect(t).not.toMatch(/\d%/);
    expect(t).not.toMatch(/Target \d/);
  });

  it("innings break: the completed first innings and the target", () => {
    const t = text(<Scoreboard view={view(breakPos)} />);
    expect(t).toContain("Innings break");
    expect(t).toContain("154 / 7");
    expect(t).toContain("Innings complete");
    expect(t).toContain("Deccan Chargers need 155 to win");
    expect(t).not.toMatch(/\d%/);
  });

  it("chase: target, runs and balls needed, rates, and the chasing team's probability", () => {
    const pos = breakPos + 30;
    const f = frames[pos]!;
    const t = text(<Scoreboard view={view(pos)} />);
    expect(t).toContain("2nd innings · Chase");
    expect(t).toContain(`Need ${f.chaseState!.runs_remaining} off ${f.chaseState!.balls_remaining}`);
    expect(t).toContain("Run rate");
    expect(t).toContain(formatProbability(f.probability!));
    expect(t).toContain(formatProbability(1 - f.probability!));
    expect(t).toContain("DCH win · chasing");
  });

  it("finished: the result, and a final probability of exactly 100% / 0%", () => {
    const t = text(<Scoreboard view={view(frames.length - 1)} />);
    expect(t).toContain("Result");
    expect(t).toContain("Deccan Chargers won by 10 wickets");
    expect(t).toContain("chase completed");
    expect(t).toContain("100%");
    expect(t).toContain("Final · the chase is decided");
  });

  it("seven-ball over: the scoreboard shows the overs the timeline shows (12.0 at the end, not 12.1)", () => {
    const t = text(<Scoreboard view={view(frames.length - 1)} />);
    expect(t).toContain("155 / 0 12.0 ov");
    expect(t).not.toContain("12.1");
    const afterSeventh = timelineIndex(2, 10, 7) + 1;
    expect(text(<Scoreboard view={view(afterSeventh)} />)).toContain("147 / 0 11.0 ov");
  });

  it("before the batting order is known (Simulated Live), stays neutral: no role colours, no sides", () => {
    const out = html(<Scoreboard view={livePreMatch} />);
    expect(out).not.toMatch(/team-badge--(chase|defend)/);
    expect(text(<Scoreboard view={livePreMatch} />)).toContain("Revealed with the first ball");
    expect(text(<Scoreboard view={livePreMatch} />)).not.toContain("Bat first");
  });
});

describe("MatchHeader and ModeBadge", () => {
  const fixture = { venue: "M Chinnaswamy Stadium", city: "Bengaluru", date: "2026-03-28", season: 2026 };

  it("Simulated Live always says it is a historical 2026 match, not a live feed", () => {
    const t = text(<MatchHeader teams={livePreMatch.teams} sides={null} mode="live" fixture={fixture} />);
    expect(t).toContain("Simulated Live");
    expect(t).toContain("Historical 2026 match (28 Mar 2026) · not a live feed");
    expect(html(<MatchHeader teams={livePreMatch.teams} sides={null} mode="live" fixture={fixture} />)).not.toMatch(/team-badge--(chase|defend)/);
  });

  it("Historical Replay is labelled as such, with the match date and the batting order", () => {
    const t = text(<MatchHeader teams={view(0).teams} sides={view(0).sides} mode="historical" fixture={match} active />);
    expect(t).toContain("Historical Replay");
    expect(t).toContain("of 27 Apr 2008");
    expect(t).not.toMatch(/simulated/i);
    expect(t.indexOf("Mumbai Indians")).toBeLessThan(t.indexOf("Deccan Chargers")); // batted first, then chased
    expect(text(<ModeBadge mode="historical" date="2008-04-27" />)).toBe("Historical Replay of 27 Apr 2008");
  });
});

describe("DeliveryTimeline", () => {
  it("lists revealed deliveries newest first, with dividers, wickets and over.ball labels", () => {
    const v = view(frames.length - 1);
    const out = html(<DeliveryTimeline items={v.items} sides={v.sides} />);
    const t = text(<DeliveryTimeline items={v.items} sides={v.sides} />);
    expect(t).toContain("Innings break");
    expect(t).toContain("DCH need 155 to win");
    expect(t).toContain("Chase begins");
    expect(t).toContain("10.7"); // the recorded seven-ball over
    expect(t).toContain("This over · 12th over, 2nd innings"); // over index 11, the last of the chase
    // newest first: the last delivery's label comes before the first chase delivery's
    expect(t.indexOf("11.6")).toBeLessThan(t.indexOf("Chase begins"));
    expect(t.indexOf("Chase begins")).toBeLessThan(t.indexOf("Innings break"));
    expect(t.indexOf("Innings break")).toBeLessThan(t.indexOf("19.6"));
    expect(out).toContain("timeline__row--wicket"); // first-innings wickets are shown in the list
  });

  it("before the first ball, says so and lists nothing", () => {
    const t = text(<DeliveryTimeline items={[]} sides={null} />);
    expect(t).toContain("No ball bowled yet.");
    expect(t).toContain("Deliveries appear here as they are bowled.");
  });
});

describe("Historical Replay controls (preserved)", () => {
  it("offer play, reset, jump to chase, every speed and the progress bar", () => {
    const playback = initialPlayback(replay.timeline.length);
    const out = html(<PlaybackControls playback={playback} dispatch={() => {}} chaseStart={breakPos} label="Ready to start" />);
    const t = text(<PlaybackControls playback={playback} dispatch={() => {}} chaseStart={breakPos} label="Ready to start" />);
    for (const label of ["Play", "Reset", "Jump to chase", "0.5x", "1x", "2x", "4x", "8x", "Ready to start"]) expect(t).toContain(label);
    expect(out).toContain(`aria-valuemax="${replay.timeline.length}"`);
    expect(out).toMatch(/<button[^>]*disabled=""[^>]*title="Back to the start"/); // reset disabled at the start
  });

  it("show pause while playing and watch again when finished", () => {
    let playback = playbackReducer(initialPlayback(replay.timeline.length), { type: "play" });
    expect(text(<PlaybackControls playback={playback} dispatch={() => {}} chaseStart={breakPos} label="" />)).toContain("Pause");
    playback = playbackReducer(playback, { type: "seek", position: replay.timeline.length });
    expect(text(<PlaybackControls playback={playback} dispatch={() => {}} chaseStart={breakPos} label="" />)).toContain("Watch again");
  });
});

describe("ProbabilityChart table (preserved)", () => {
  it("lists every revealed chase point with its ball, event, score and probability", () => {
    const f = frames.at(-1)!;
    const out = html(<ProbabilityChart points={f.chasePoints} chasingTeam={replay.chasing_team} battingFirst={replay.defending_team} />);
    const rows = out.match(/<tr>/g)!.length - 1; // minus the header row
    expect(rows).toBe(f.chasePoints.length);
    const t = text(<ProbabilityChart points={f.chasePoints} chasingTeam={replay.chasing_team} />);
    expect(t).toContain("Start");
    expect(t).toContain("Chance that Deccan Chargers (chasing) win, after every ball");
  });
});
