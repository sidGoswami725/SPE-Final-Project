// The Simulated Live controller against a fake server built from real captured responses. The fake is
// stateless like the real one: every answer depends only on the cursor it is given.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import type { LiveApi } from "../api/live";
import { LIVE_BREAK, LIVE_END, live1527674 as live, liveAt, liveStateAt } from "../test/fixtures";
import { LiveController, storageKey, type StorageLike } from "./liveController";
import { intervalMs } from "./playback";

const MATCH = "1527674";
const KEY = storageKey(MATCH);
const CHASE_START = LIVE_BREAK + 1;

type Kind = "start" | "advance" | "state";
type Call = { kind: Kind; cursor: string | null };

function fakeServer() {
  const positionOf = new Map<string, number>([[live.start.cursor, 0]]);
  for (const s of live.steps) positionOf.set(s.cursor, s.position);
  const calls: Call[] = [];
  const failures: Partial<Record<Kind, unknown[]>> = {};
  let inFlight = 0;
  let maxInFlight = 0;
  let held: (() => void)[] | null = null; // when set, responses wait until release()

  async function respond<T>(kind: Kind, cursor: string | null, answer: () => T): Promise<T> {
    calls.push({ kind, cursor });
    inFlight += 1;
    maxInFlight = Math.max(maxInFlight, inFlight);
    try {
      if (held) await new Promise<void>((resolve) => held!.push(resolve));
      else await Promise.resolve();
      const failure = failures[kind]?.shift();
      if (failure) throw failure;
      return answer();
    } finally {
      inFlight -= 1;
    }
  }

  const position = (cursor: string) => {
    const p = positionOf.get(cursor);
    if (p === undefined) throw new ApiError(400, "invalid cursor signature");
    return p;
  };

  const api: LiveApi = {
    start: vi.fn(() => respond("start", null, () => live.start)),
    advance: vi.fn((_id: string, cursor: string) =>
      respond("advance", cursor, () => {
        const p = position(cursor);
        if (p === LIVE_END) throw new ApiError(409, "simulation finished; start a new session");
        return liveAt(p + 1);
      }),
    ),
    state: vi.fn((_id: string, cursor: string) => respond("state", cursor, () => liveStateAt(position(cursor)))),
  };

  return {
    api,
    calls,
    get maxInFlight() {
      return maxInFlight;
    },
    failNext(kind: Kind, ...errors: unknown[]) {
      (failures[kind] ??= []).push(...errors);
    },
    hold() {
      held = [];
    },
    release() {
      const waiting = held ?? [];
      held = null;
      for (const resolve of waiting) resolve();
    },
    count: (kind: Kind) => calls.filter((c) => c.kind === kind).length,
  };
}

function memoryStorage(initial: Record<string, string> = {}): StorageLike & { data: Map<string, string> } {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem: (k) => data.get(k) ?? null,
    setItem: (k, v) => void data.set(k, v),
    removeItem: (k) => void data.delete(k),
  };
}

// A macrotask turn (MessageChannel is not faked), so pending promise chains settle.
const flush = () =>
  new Promise<void>((resolve) => {
    const channel = new MessageChannel();
    channel.port1.onmessage = () => {
      channel.port1.close();
      resolve();
    };
    channel.port2.postMessage(null);
  });

async function settle() {
  for (let i = 0; i < 5; i += 1) await flush();
}

/** Let playback run: one interval at a time, until `done` or the guard runs out. */
async function runUntil(c: LiveController, done: () => boolean, guard = 400) {
  for (let i = 0; i < guard && !done(); i += 1) {
    vi.advanceTimersByTime(intervalMs(c.getState().speed));
    await settle();
  }
}

const status = (c: LiveController) => c.getState().data?.session.status;
const position = (c: LiveController) => c.getState().data?.session.position;

let server: ReturnType<typeof fakeServer>;
let storage: ReturnType<typeof memoryStorage>;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  server = fakeServer();
  storage = memoryStorage();
});

afterEach(() => vi.useRealTimers());

const make = () => new LiveController(MATCH, server.api, storage);

async function startedAt(target: number) {
  const c = make();
  c.start({ play: false });
  await settle();
  for (let p = 0; p < target; p += 1) {
    if (status(c) === "innings_break") c.play();
    else c.step();
    await settle();
    c.pause();
  }
  expect(position(c)).toBe(target);
  return c;
}

describe("starting", () => {
  it("starts a session with one request, stores its cursor verbatim and reveals nothing", async () => {
    const c = make();
    c.start({ play: false });
    expect(c.getState().request).toBe("start");
    await settle();
    expect(server.count("start")).toBe(1);
    expect(c.getState()).toMatchObject({ request: null, playing: false, ended: false, error: null });
    expect(position(c)).toBe(0);
    expect(c.getState().data!.entries).toEqual([]);
    expect(storage.data.get(KEY)).toBe(live.start.cursor);
  });

  it("with play, asks for the first ball one interval after the session starts", async () => {
    const c = make();
    c.start();
    await settle();
    expect(server.count("advance")).toBe(0);
    vi.advanceTimersByTime(intervalMs(c.getState().speed));
    await settle();
    expect(server.calls.at(-1)).toEqual({ kind: "advance", cursor: live.start.cursor });
    expect(position(c)).toBe(1);
  });

  it("never restores or starts on its own when nothing is stored", async () => {
    make().restore();
    await settle();
    expect(server.calls).toEqual([]);
  });
});

describe("playing through a match", () => {
  it("sends each response's cursor unchanged with the next advance, and pauses itself at the innings break", async () => {
    const c = make();
    c.setSpeed(8);
    c.start();
    await runUntil(c, () => status(c) === "innings_break");

    const advances = server.calls.filter((call) => call.kind === "advance");
    expect(advances).toHaveLength(LIVE_BREAK);
    expect(advances.map((a) => a.cursor)).toEqual([live.start.cursor, ...live.steps.slice(0, LIVE_BREAK - 1).map((s) => s.cursor)]);
    expect(c.getState()).toMatchObject({ playing: false, heldAtBreak: true, request: null });
    expect(c.getState().data!.session.target).toBe(liveAt(LIVE_BREAK).target);
    expect(c.getState().data!.session.win_probability).toBeNull(); // nothing about the chase yet
    expect(storage.data.get(KEY)).toBe(liveAt(LIVE_BREAK).cursor);

    vi.advanceTimersByTime(60_000); // held: no request while waiting
    await settle();
    expect(server.count("advance")).toBe(LIVE_BREAK);
  });

  it("continues to the chase on request and builds the probability history from API predictions only", async () => {
    const c = await startedAt(LIVE_BREAK);
    c.setSpeed(8);
    c.play(); // "Continue to the chase"
    expect(c.getState().heldAtBreak).toBe(false);
    await settle();
    expect(status(c)).toBe("chase");
    expect(c.getState().data!.session.win_probability).toBe(liveAt(CHASE_START).win_probability);

    await runUntil(c, () => position(c) === 170);
    const probabilities = c.getState().data!.entries.slice(CHASE_START - 1).map((e) => e.win_probability);
    expect(probabilities).toEqual(live.steps.slice(CHASE_START - 1, 170).map((s) => s.win_probability));
  });

  it("stops at the deciding ball, shows the result and sends nothing more", async () => {
    const c = await startedAt(200);
    c.setSpeed(8);
    c.play();
    await runUntil(c, () => status(c) === "finished");
    expect(position(c)).toBe(LIVE_END);
    expect(c.getState()).toMatchObject({ playing: false, ended: false, error: null });
    expect(c.getState().data!.session.result).toEqual(liveAt(LIVE_END).result);
    const sent = server.calls.length;
    c.play();
    c.step();
    vi.advanceTimersByTime(60_000);
    await settle();
    expect(server.calls).toHaveLength(sent);
  });

  it("step reveals exactly one entry", async () => {
    const c = await startedAt(10);
    c.step();
    await settle();
    expect(position(c)).toBe(11);
    expect(c.getState().playing).toBe(false);
    vi.advanceTimersByTime(60_000);
    await settle();
    expect(position(c)).toBe(11);
  });

  it("pause stops the chain; the speed sets the wait between requests", async () => {
    const c = make();
    c.start();
    await settle();
    c.setSpeed(2);
    vi.advanceTimersByTime(intervalMs(2) - 1);
    await settle();
    expect(server.count("advance")).toBe(0);
    vi.advanceTimersByTime(1);
    await settle();
    expect(server.count("advance")).toBe(1);
    c.pause();
    vi.advanceTimersByTime(60_000);
    await settle();
    expect(server.count("advance")).toBe(1);
  });
});

describe("one request at a time", () => {
  it("ignores clicks while a request is in flight", async () => {
    const c = await startedAt(5);
    server.hold();
    c.step();
    c.step();
    c.play();
    c.step();
    expect(server.count("advance")).toBe(5 + 1);
    server.release();
    await settle();
    expect(position(c)).toBe(6);
  });

  it("never has two requests open during automatic playback, even with slow responses", async () => {
    const c = make();
    c.setSpeed(8);
    c.start();
    await settle();
    for (let i = 0; i < 30; i += 1) {
      server.hold();
      vi.advanceTimersByTime(intervalMs(8) * 5); // the timer fires once; the response is still pending
      c.step();
      c.play();
      await settle();
      server.release();
      await settle();
    }
    expect(server.maxInFlight).toBe(1);
    expect(position(c)).toBe(30);
    expect(c.getState().data!.entries.map((e) => e.seq)).toEqual(Array.from({ length: 30 }, (_, i) => i + 1));
  });
});

describe("reload recovery", () => {
  it("restores a stored session through the state endpoint with the stored cursor", async () => {
    storage.data.set(KEY, liveAt(156).cursor);
    const c = make();
    c.restore();
    await settle();
    expect(server.calls).toEqual([{ kind: "state", cursor: liveAt(156).cursor }]);
    expect(position(c)).toBe(156);
    expect(c.getState().data!.entries).toHaveLength(156);
    expect(c.getState().playing).toBe(false); // waits for the user
  });

  it("restored at the innings break, it waits on Continue to the chase", async () => {
    storage.data.set(KEY, liveAt(LIVE_BREAK).cursor);
    const c = make();
    c.restore();
    await settle();
    expect(c.getState()).toMatchObject({ heldAtBreak: true, playing: false });
  });

  it("a stored cursor the server rejects as expired is removed, and no new session is started", async () => {
    storage.data.set(KEY, liveAt(20).cursor);
    server.failNext("state", new ApiError(410, "session expired; start a new session"));
    const c = make();
    c.restore();
    await settle();
    expect(c.getState()).toMatchObject({ ended: true, data: null, error: { kind: "expired", retry: null } });
    expect(storage.data.has(KEY)).toBe(false);
    expect(server.count("start")).toBe(0);
  });

  it("keeps working without storage (privacy mode)", async () => {
    const broken: StorageLike = {
      getItem: () => {
        throw new Error("denied");
      },
      setItem: () => {
        throw new Error("denied");
      },
      removeItem: () => {
        throw new Error("denied");
      },
    };
    const c = new LiveController(MATCH, server.api, broken);
    c.restore();
    c.start({ play: false });
    await settle();
    c.step();
    await settle();
    expect(position(c)).toBe(1);
  });
});

describe("errors", () => {
  it("409 because the match is over: the state endpoint confirms it and the result is shown", async () => {
    const c = await startedAt(LIVE_END - 1);
    // Another tab (same cursor chain) already revealed the last ball; this tab's next advance is refused.
    server.failNext("advance", new ApiError(409, "simulation finished; start a new session"));
    const stateAnswer = server.api.state as ReturnType<typeof vi.fn>;
    stateAnswer.mockImplementationOnce(async () => liveStateAt(LIVE_END));
    c.step();
    await settle();
    expect(server.api.state).toHaveBeenLastCalledWith(MATCH, liveAt(LIVE_END - 1).cursor, expect.anything());
    expect(status(c)).toBe("finished");
    expect(c.getState()).toMatchObject({ ended: false, error: null, playing: false });
  });

  it("409 because the model or data changed: the session ends and its cursor is never sent again", async () => {
    const c = await startedAt(30);
    server.failNext("advance", new ApiError(409, "model changed since the session started"));
    server.failNext("state", new ApiError(409, "model changed since the session started"));
    c.play();
    await settle();
    expect(c.getState()).toMatchObject({ ended: true, playing: false, error: { kind: "conflict", retry: null } });
    expect(storage.data.has(KEY)).toBe(false);
    const sent = server.calls.length;
    c.play();
    c.step();
    c.retry();
    vi.advanceTimersByTime(60_000);
    await settle();
    expect(server.calls).toHaveLength(sent);
    expect(position(c)).toBe(30); // what was revealed stays visible
  });

  it("410 expired: the session ends, the user is asked for a new one, and a new one starts from the first ball", async () => {
    const c = await startedAt(40);
    server.failNext("advance", new ApiError(410, "session expired; start a new session"));
    c.play();
    await settle();
    expect(c.getState()).toMatchObject({ ended: true, error: { kind: "expired", retry: null } });
    expect(storage.data.has(KEY)).toBe(false);
    c.start({ play: false });
    await settle();
    expect(server.calls.at(-1)).toEqual({ kind: "start", cursor: null });
    expect(c.getState()).toMatchObject({ ended: false, error: null });
    expect(position(c)).toBe(0);
  });

  it("400 invalid cursor: the session ends", async () => {
    const c = await startedAt(3);
    server.failNext("advance", new ApiError(400, "invalid cursor signature"));
    c.step();
    await settle();
    expect(c.getState()).toMatchObject({ ended: true, error: { kind: "invalid", retry: null } });
  });

  it.each([
    ["503", new ApiError(503, "Simulated Live is not configured"), "unavailable"],
    ["a network error", new ApiError(0, "Cannot reach the server"), "network"],
    ["an unreadable response", new ApiError(200, "The server sent an unreadable response"), "server"],
  ])("%s pauses playback; Retry sends the same cursor and nothing is skipped", async (_name, error, kind) => {
    const c = await startedAt(60);
    c.setSpeed(8);
    c.play();
    await settle();
    expect(position(c)).toBe(61);
    server.failNext("advance", error);
    vi.advanceTimersByTime(intervalMs(8));
    await settle();
    expect(c.getState()).toMatchObject({ playing: false, ended: false, error: { kind, retry: "advance" } });
    expect(storage.data.get(KEY)).toBe(liveAt(61).cursor);
    vi.advanceTimersByTime(60_000);
    await settle();
    expect(server.count("advance")).toBe(62); // stopped after the failure

    c.retry();
    await settle();
    expect(server.calls.at(-1)).toEqual({ kind: "advance", cursor: liveAt(61).cursor });
    expect(position(c)).toBe(62);
    expect(c.getState().error).toBeNull();
  });

  it("503 on start can be retried", async () => {
    server.failNext("start", new ApiError(503, "Simulated Live is not configured"));
    const c = make();
    c.start({ play: false });
    await settle();
    expect(c.getState()).toMatchObject({ data: null, error: { kind: "unavailable", retry: "start" } });
    c.retry();
    await settle();
    expect(position(c)).toBe(0);
    expect(server.count("start")).toBe(2);
  });

  it("an advance response that does not follow on is not shown; the state endpoint resynchronises", async () => {
    const c = await startedAt(8);
    const advance = server.api.advance as ReturnType<typeof vi.fn>;
    advance.mockImplementationOnce(async () => liveAt(10)); // skips 9
    c.step();
    await settle();
    expect(server.calls.at(-1)).toEqual({ kind: "state", cursor: liveAt(10).cursor });
    expect(position(c)).toBe(10);
    expect(c.getState().data!.entries.map((e) => e.seq)).toEqual(Array.from({ length: 10 }, (_, i) => i + 1));
  });
});

describe("leaving the page", () => {
  it("dispose stops the timer and ignores a response that arrives later", async () => {
    const c = make();
    c.start();
    await settle();
    server.hold();
    vi.advanceTimersByTime(intervalMs(c.getState().speed));
    c.dispose();
    server.release();
    await settle();
    expect(position(c)).toBe(0);
    expect(c.getState().request).toBeNull();
    vi.advanceTimersByTime(60_000);
    await settle();
    expect(server.count("advance")).toBe(1);
  });

  it("notifies subscribers on every change and stops after unsubscribe", async () => {
    const c = make();
    const listener = vi.fn();
    const unsubscribe = c.subscribe(listener);
    c.start({ play: false });
    await settle();
    expect(listener).toHaveBeenCalled();
    const calls = listener.mock.calls.length;
    unsubscribe();
    c.step();
    await settle();
    expect(listener).toHaveBeenCalledTimes(calls);
  });
});
