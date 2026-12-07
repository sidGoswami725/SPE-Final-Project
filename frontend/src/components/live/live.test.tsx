import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ApiError } from "../../api/client";
import type { LiveApi } from "../../api/live";
import type { LiveMatchList } from "../../api/types";
import { formatProbability } from "../../lib/format";
import { LiveController, type LiveControllerState } from "../../lib/liveController";
import { fromState, liveView } from "../../lib/liveSession";
import { LIVE_BREAK, LIVE_END, live1527674 as live, liveAt, liveStateAt } from "../../test/fixtures";
import { canStep, liveLabel, primaryAction } from "./LiveControls";
import { LiveFixture, LiveMatchListView } from "./LiveMatchListPage";
import { LiveDashboard } from "./LivePage";

// Static rendering of Simulated Live at each point of a real captured session: what is shown, and above all
// what is not shown yet.

const text = (el: React.ReactElement) =>
  renderToStaticMarkup(el)
    .replace(/<[^>]+>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&#x27;/g, "'")
    .replace(/\s+/g, " ")
    .trim();

const unused = () => Promise.reject(new Error("no requests in a static render"));
const controller = new LiveController("1527674", { start: unused, advance: unused, state: unused } as LiveApi, null);
const TARGET = liveAt(LIVE_BREAK).target!; // 202

function stateAt(position: number | null, patch: Partial<LiveControllerState> = {}): LiveControllerState {
  return {
    data: position === null ? null : fromState(liveStateAt(position)),
    request: null,
    playing: false,
    speed: 1,
    heldAtBreak: false,
    ended: false,
    error: null,
    ...patch,
  };
}

function dashboard(state: LiveControllerState) {
  const el = <LiveDashboard match={live.match} state={state} view={liveView(state.data, live.match)} controller={controller} />;
  return { html: renderToStaticMarkup(el), text: text(el) };
}

describe("Simulated Live match page", () => {
  it("always says it is a historical 2026 match and not a live feed", () => {
    for (const p of [null, 0, 40, LIVE_BREAK, 180, LIVE_END]) {
      expect(dashboard(stateAt(p)).text).toContain("Historical 2026 match (28 Mar 2026) · not a live feed");
    }
  });

  it("before a session: neutral teams, an explanation and a start button, nothing else", () => {
    const { html, text: t } = dashboard(stateAt(null));
    expect(t).toContain("Royal Challengers Bengaluru v Sunrisers Hyderabad"); // alphabetical
    expect(html).not.toMatch(/team-badge--(defend|chase)/);
    expect(t).toContain("How Simulated Live works");
    expect(t).toContain("Start simulation");
    expect(html).not.toContain("winprob__value");
    expect(t).not.toMatch(new RegExp(`\\b${TARGET}\\b`));
  });

  it("first innings: the score and the balls so far, but no target, probability or result", () => {
    const { html, text: t } = dashboard(stateAt(40));
    expect(t).toContain(`1st innings · ${liveAt(40).scoreboard!.overs} overs`);
    expect(t).toContain("Set at the innings break");
    expect(html).toContain("team-badge--defend"); // the batting order is now known
    expect(html).not.toContain("winprob__value");
    expect(t).not.toMatch(/need \d+ to win/);
    expect(t).not.toContain("won by");
    expect(t).toContain("No chase balls yet.");
  });

  it("shows extras with their real ball numbers (a wide shares the number of the next ball)", () => {
    const { text: t } = dashboard(stateAt(12)); // 1.4 wd at 10, 1.5 wd at 12
    expect(t).toMatch(/1\.5 extra/);
    expect(t).toMatch(/1\.4 extra/);
  });

  it("innings break: the target appears and playback waits for Continue to the chase", () => {
    const { html, text: t } = dashboard(stateAt(LIVE_BREAK, { heldAtBreak: true }));
    expect(t).toContain(`need ${TARGET} to win`);
    expect(t).toContain("Continue to the chase");
    expect(html).not.toContain("winprob__value");
    expect(html).toMatch(/phase-steps__step--current" aria-current="step">Break/);
  });

  it("chase: the API's probability on the scoreboard and as the chart's latest value", () => {
    const { text: t } = dashboard(stateAt(180));
    const p = formatProbability(liveAt(180).win_probability!);
    expect(t).toContain(p);
    expect(t).toContain(`Chase · ${liveAt(180).scoreboard!.overs} overs`);
    expect(t).not.toContain("won by");
    expect(t).toContain("180 revealed");
  });

  it("finished: the result, and a new simulation instead of more balls", () => {
    const { html, text: t } = dashboard(stateAt(LIVE_END));
    expect(t).toContain("Royal Challengers Bengaluru won by 6 wickets");
    expect(t).toContain("New simulation");
    expect(t).toContain("Match complete");
    expect(html).toMatch(/phase-steps__step--current" aria-current="step">Result/);
  });

  it("an expired session keeps what was shown and asks for a new simulation", () => {
    const state = stateAt(90, {
      ended: true,
      error: { kind: "expired", message: "session expired; start a new session", retry: null },
    });
    const { text: t } = dashboard(state);
    expect(t).toContain("This simulation has expired");
    expect(t).toContain("Start a new simulation");
    expect(t).not.toContain("Try again");
    expect(t).toContain(`${liveAt(90).scoreboard!.runs}`);
    expect(canStep(state)).toBe(false);
  });

  it("a network error offers a retry of the same request", () => {
    const state = stateAt(30, { error: { kind: "network", message: "Cannot reach the server.", retry: "advance" } });
    const { text: t } = dashboard(state);
    expect(t).toContain("Cannot reach the server");
    expect(t).toContain("Nothing was skipped");
    expect(primaryAction(state, controller).text).toBe("Try again");
  });

  it("a model or data change ends the session", () => {
    const state = stateAt(30, { ended: true, error: { kind: "conflict", message: "model changed", retry: null } });
    expect(dashboard(state).text).toContain("The server's model or match data has changed");
  });

  it("while resuming after a reload, says so instead of offering a start", () => {
    const { text: t } = dashboard(stateAt(null, { request: "restore" }));
    expect(t).toContain("Resuming your simulation");
    expect(t).not.toContain("How Simulated Live works");
  });
});

describe("Simulated Live controls", () => {
  const label = (s: LiveControllerState) => primaryAction(s, controller).text;

  it("the main button follows the session", () => {
    expect(label(stateAt(null))).toBe("Start simulation");
    expect(label(stateAt(null, { request: "start" }))).toBe("Starting…");
    expect(label(stateAt(0))).toBe("Play");
    expect(label(stateAt(20))).toBe("Resume");
    expect(label(stateAt(20, { playing: true }))).toBe("Pause");
    expect(label(stateAt(LIVE_BREAK, { heldAtBreak: true }))).toBe("Continue to the chase");
    expect(label(stateAt(LIVE_END))).toBe("New simulation");
    expect(label(stateAt(20, { ended: true }))).toBe("New simulation");
    expect(primaryAction(stateAt(null, { request: "start" }), controller).run).toBeNull();
  });

  it("Next ball only when one request can be sent", () => {
    expect(canStep(stateAt(20))).toBe(true);
    expect(canStep(stateAt(20, { request: "advance" }))).toBe(false);
    expect(canStep(stateAt(20, { playing: true }))).toBe(false);
    expect(canStep(stateAt(LIVE_END))).toBe(false);
    expect(canStep(stateAt(null))).toBe(false);
  });

  it("labels the position by phase", () => {
    const at = (p: number) => liveLabel(stateAt(p), liveView(stateAt(p).data, live.match));
    expect(at(0)).toBe("Ready for the first ball");
    expect(at(LIVE_BREAK)).toBe("Innings break");
    expect(at(LIVE_BREAK + 1)).toBe("Chase about to start");
    expect(at(LIVE_END)).toBe("Match complete");
  });
});

describe("Simulated Live match list", () => {
  const list = (state: Parameters<typeof LiveMatchListView>[0]["list"]) => text(<LiveMatchListView list={state} />);
  const retry = () => {};

  it("loading, error and empty states", () => {
    expect(list({ status: "loading", data: null, error: null, retry })).toContain("Loading 2026 matches");
    const unavailable = new ApiError(503, "Simulated Live is not configured");
    const t = list({ status: "error", data: null, error: unavailable, retry });
    expect(t).toContain("2026 matches could not be loaded");
    expect(t).toContain("Simulated Live is not configured");
    expect(t).toContain("Try again");
    const empty: LiveMatchList = { ...live.list, count: 0, matches: [] };
    expect(list({ status: "success", data: empty, error: null, retry })).toContain("No 2026 matches available");
  });

  it("lists matches by month with pre-match facts only, and the disclaimer", () => {
    const data: LiveMatchList = { ...live.list, count: live.list.matches.length };
    const t = list({ status: "success", data, error: null, retry });
    expect(t).toContain("not a live feed");
    expect(t).toContain("March 2026");
    expect(t).toContain("3 matches");
    expect(t).not.toContain("won");
    expect(t).not.toContain("Target");
  });

  it("a fixture links to its simulation with neutral teams and a hidden result", () => {
    const html = renderToStaticMarkup(<LiveFixture match={live.match} />);
    expect(html).toContain('href="#/live/1527674"');
    expect(html).not.toMatch(/team-badge--(defend|chase)/);
    expect(text(<LiveFixture match={live.match} />)).toContain("Start simulation Result hidden");
  });
});
