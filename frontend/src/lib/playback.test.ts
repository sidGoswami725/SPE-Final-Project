import { describe, expect, it } from "vitest";
import { initialPlayback, intervalMs, playbackReducer, type PlaybackAction, type PlaybackState } from "./playback";

const run = (state: PlaybackState, ...actions: PlaybackAction[]) => actions.reduce(playbackReducer, state);
const tick = { type: "tick" } as const;

describe("playback", () => {
  it("starts ready at position 0 with the default 1x speed", () => {
    expect(initialPlayback(5)).toEqual({ length: 5, position: 0, status: "ready", speed: 1 });
    expect(intervalMs(1)).toBe(1000);
    expect(intervalMs(4)).toBe(250);
    expect(intervalMs(0.5)).toBe(2000);
  });

  it("play reveals the first entry at once, then each tick reveals exactly one more, in order", () => {
    let s = run(initialPlayback(4), { type: "play" });
    expect(s).toMatchObject({ position: 1, status: "playing" });
    const positions = [s.position];
    while (s.status === "playing") {
      s = playbackReducer(s, tick);
      positions.push(s.position);
    }
    expect(positions).toEqual([1, 2, 3, 4]);
    expect(s.status).toBe("finished");
  });

  it("stops at the end: further ticks and play do nothing", () => {
    const end = run(initialPlayback(2), { type: "play" }, tick);
    expect(end).toMatchObject({ position: 2, status: "finished" });
    expect(run(end, tick, tick, { type: "play" })).toEqual(end);
  });

  it("pause freezes the position; resume continues from it", () => {
    const paused = run(initialPlayback(10), { type: "play" }, tick, { type: "pause" });
    expect(paused).toMatchObject({ position: 2, status: "paused" });
    expect(run(paused, tick, tick)).toEqual(paused); // a stray timer tick changes nothing while paused
    const resumed = run(paused, { type: "play" });
    expect(resumed).toMatchObject({ position: 2, status: "playing" });
    expect(run(resumed, tick).position).toBe(3);
  });

  it("ticks are ignored before play", () => {
    expect(run(initialPlayback(3), tick)).toEqual(initialPlayback(3));
  });

  it("reset returns to the initial state and keeps the chosen speed", () => {
    const s = run(initialPlayback(10), { type: "speed", speed: 4 }, { type: "play" }, tick, tick);
    expect(run(s, { type: "reset" })).toEqual({ length: 10, position: 0, status: "ready", speed: 4 });
    const finished = run(initialPlayback(1), { type: "play" });
    expect(run(finished, { type: "reset" }).status).toBe("ready");
  });

  it("speed changes keep the position and status; unknown speeds are ignored", () => {
    const s = run(initialPlayback(10), { type: "play" }, tick);
    expect(run(s, { type: "speed", speed: 0.5 })).toMatchObject({ position: 2, status: "playing", speed: 0.5 });
    expect(run(s, { type: "speed", speed: 3 as never }).speed).toBe(1);
  });

  it("seek clamps to the timeline and keeps playing or pauses", () => {
    const ready = initialPlayback(10);
    expect(run(ready, { type: "seek", position: 6 })).toMatchObject({ position: 6, status: "paused" });
    expect(run(ready, { type: "play" }, { type: "seek", position: 6 })).toMatchObject({ position: 6, status: "playing" });
    expect(run(ready, { type: "seek", position: 99 })).toMatchObject({ position: 10, status: "finished" });
    expect(run(ready, { type: "seek", position: -3 })).toMatchObject({ position: 0, status: "ready" });
  });

  it("an empty timeline is finished from the start", () => {
    expect(initialPlayback(0).status).toBe("finished");
    expect(run(initialPlayback(0), { type: "play" }, tick).position).toBe(0);
  });
});
