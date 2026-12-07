// Simulated Live session control: plain TypeScript (no React), so it can be tested with fake timers.
//
// - One request at a time. Actions while a request is in flight are ignored, so a double click or a fast
//   timer can never send two advances, and a single action reveals at most one entry.
// - Playback is a chain: the next advance is scheduled only after the previous response has been applied, so
//   every entry comes from the backend and the speed is only the pause between requests. Nothing is preloaded.
// - The cursor is the exact string of the latest accepted response. It is sent back unchanged, stored
//   unchanged (sessionStorage, for reload recovery) and never parsed. A cursor the server rejects as expired,
//   invalid or out of date is deleted and never sent again; the user is asked to start a new simulation.
// - Network errors and 503 pause playback and keep the cursor: Retry sends the same cursor, and because the
//   server is stateless and deterministic the same request gives the same next entry (nothing is skipped).
// - Playback pauses itself at the innings break ("Continue to the chase") and stops when the match ends.

import { ApiError } from "../api/client";
import type { LiveApi } from "../api/live";
import type { LiveStateResponse, LiveStepResponse } from "../api/types";
import { applyAdvance, fromStart, fromState, type LiveData } from "./liveSession";
import { DEFAULT_SPEED, SPEEDS, intervalMs, type Speed } from "./playback";

export type LiveErrorKind =
  | "network" // no response (offline, backend down, interrupted)
  | "unavailable" // 503: Simulated Live not configured or the model not loaded
  | "server" // 5xx or an unusable response
  | "expired" // 410
  | "invalid" // 400: tampered cursor or a cursor for another match
  | "conflict" // 409: the model or the data changed since the session started
  | "not_found" // 404: not in the simulated-live set
  | "bad_request"; // 422

export type LiveRequest = "start" | "advance" | "restore";

export interface LiveError {
  kind: LiveErrorKind;
  message: string;
  retry: LiveRequest | null; // what Retry sends again (with the same cursor); null when only a new session helps
}

export interface LiveControllerState {
  data: LiveData | null; // null before a session exists
  request: LiveRequest | null; // the one request in flight
  playing: boolean;
  speed: Speed;
  heldAtBreak: boolean; // paused automatically at the innings break
  ended: boolean; // the session can no longer be used: a new simulation is needed
  error: LiveError | null;
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export const storageKey = (matchId: string) => `ipl.simulatedLive.v1.${matchId}`;

const ENDS_SESSION: Partial<Record<number, LiveErrorKind>> = { 400: "invalid", 404: "not_found", 409: "conflict", 410: "expired", 422: "bad_request" };

export class LiveController {
  private state: LiveControllerState = {
    data: null,
    request: null,
    playing: false,
    speed: DEFAULT_SPEED,
    heldAtBreak: false,
    ended: false,
    error: null,
  };
  private readonly listeners = new Set<() => void>();
  private timer: ReturnType<typeof setTimeout> | null = null;
  private abort: AbortController | null = null;
  private generation = 0; // responses from an older generation (superseded or disposed) are ignored

  constructor(
    private readonly matchId: string,
    private readonly api: LiveApi,
    private readonly storage: StorageLike | null,
  ) {}

  // ---- store interface (useSyncExternalStore) ----

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getState = () => this.state;

  // ---- actions ----

  /** On page load: continue a stored session from its cursor (state endpoint). Never starts one by itself. */
  restore(): void {
    if (this.state.request || this.state.data) return;
    const cursor = this.readCursor();
    if (cursor === null) return;
    this.run("restore", (signal) => this.api.state(this.matchId, cursor, signal), (r) => this.applyState(r));
  }

  /** A new session from the first ball, replacing any current one. Playback starts after one interval. */
  start({ play = true }: { play?: boolean } = {}): void {
    this.clearTimer();
    this.removeCursor();
    this.set({ data: null, playing: false, heldAtBreak: false, ended: false, error: null });
    this.run("start", (signal) => this.api.start(this.matchId, signal), (r) => {
      const data = fromStart(r);
      if (!data) return this.set({ error: { kind: "server", message: "The server sent an unexpected response.", retry: "start" } });
      this.accept(data);
      if (play) {
        this.set({ playing: true });
        this.schedule();
      }
    });
  }

  /** Reveal exactly one more entry. */
  step(): void {
    if (!this.canAdvance()) return;
    this.set({ heldAtBreak: false });
    this.advance();
  }

  /** Advance automatically, one entry per interval (also "Continue to the chase"). */
  play(): void {
    if (!this.canAdvance()) return;
    this.set({ playing: true, heldAtBreak: false });
    this.advance();
  }

  pause(): void {
    this.clearTimer();
    if (this.state.playing) this.set({ playing: false });
  }

  setSpeed(speed: Speed): void {
    if (!SPEEDS.includes(speed) || speed === this.state.speed) return;
    this.set({ speed });
    if (this.timer !== null) this.schedule(); // the pending pause uses the new speed
  }

  /** Send the failed request again: the same cursor, so the same next entry. */
  retry(): void {
    const retry = this.state.error?.retry;
    if (!retry || this.state.request) return;
    this.set({ error: null });
    if (retry === "start") this.start();
    else if (retry === "restore") this.restore();
    else this.advance();
  }

  /** Stop everything (leaving the page, switching match). Late responses are ignored. */
  dispose(): void {
    this.generation += 1;
    this.abort?.abort();
    this.abort = null;
    this.clearTimer();
    if (this.state.request) this.set({ request: null });
  }

  // ---- internals ----

  private canAdvance(): boolean {
    const { data, request, ended, error } = this.state;
    return !request && !ended && !error && data !== null && data.session.status !== "finished";
  }

  private advance(): void {
    const data = this.state.data!;
    const cursor = data.session.cursor;
    this.run("advance", (signal) => this.api.advance(this.matchId, cursor, signal), (r) => this.applyStep(data, r));
  }

  private applyStep(held: LiveData, response: LiveStepResponse): void {
    const next = applyAdvance(held, response);
    if (!next) {
      // Not the entry that follows what is held: ask the server what the session holds now.
      const cursor = response.session_id === held.session.session_id ? response.cursor : held.session.cursor;
      return this.resync(cursor);
    }
    this.accept(next);
    this.afterReveal();
  }

  private applyState(response: LiveStateResponse): void {
    const data = fromState(response);
    if (!data) return this.set({ error: { kind: "server", message: "The server sent an inconsistent state.", retry: null }, playing: false });
    this.accept(data);
    if (data.session.status === "innings_break") this.set({ heldAtBreak: true, playing: false });
    else if (data.session.status === "finished") this.set({ playing: false });
    else if (this.state.playing) this.schedule();
  }

  /** After a newly revealed entry: stop at the end, hold at the innings break, or schedule the next one. */
  private afterReveal(): void {
    const status = this.state.data!.session.status;
    if (status === "finished") this.set({ playing: false });
    else if (status === "innings_break") this.set({ playing: false, heldAtBreak: true });
    else if (this.state.playing) this.schedule();
  }

  private resync(cursor: string): void {
    this.run("restore", (signal) => this.api.state(this.matchId, cursor, signal), (r) => this.applyState(r));
  }

  private run<T>(kind: LiveRequest, call: (signal: AbortSignal) => Promise<T>, onSuccess: (response: T) => void): void {
    const generation = ++this.generation;
    this.abort?.abort();
    const abort = new AbortController();
    this.abort = abort;
    this.set({ request: kind });
    call(abort.signal).then(
      (response) => {
        if (generation !== this.generation) return;
        this.abort = null;
        this.set({ request: null });
        onSuccess(response);
      },
      (error: unknown) => {
        if (generation !== this.generation) return;
        this.abort = null;
        this.set({ request: null });
        if ((error as Error)?.name === "AbortError") return;
        this.fail(kind, error);
      },
    );
  }

  private fail(kind: LiveRequest, error: unknown): void {
    this.clearTimer();
    const status = error instanceof ApiError ? error.status : -1;
    const detail = error instanceof Error ? error.message : "Unknown error";

    if (status === 409 && kind === "advance") {
      // Either the match is over (the session is still valid) or the model/data changed (it is not): the state
      // endpoint tells which, without reading the error text.
      const cursor = this.state.data!.session.cursor;
      this.set({ playing: false });
      return this.resync(cursor);
    }
    const ends = ENDS_SESSION[status];
    if (ends && kind !== "start") {
      this.removeCursor();
      return this.set({ ended: true, playing: false, heldAtBreak: false, error: { kind: ends, message: detail, retry: null } });
    }
    const kindOf: LiveErrorKind =
      status === 0 ? "network" : status === 503 ? "unavailable" : ends ?? "server";
    const retry = kind === "start" && ends ? null : kind;
    this.set({ playing: false, error: { kind: kindOf, message: detail, retry } });
  }

  private accept(data: LiveData): void {
    this.writeCursor(data.session.cursor);
    this.set({ data });
  }

  private schedule(): void {
    this.clearTimer();
    this.timer = setTimeout(() => {
      this.timer = null;
      if (this.state.playing && this.canAdvance()) this.advance();
    }, intervalMs(this.state.speed));
  }

  private clearTimer(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
  }

  private set(patch: Partial<LiveControllerState>): void {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  // sessionStorage can be unavailable (privacy modes) or full: recovery is then simply not offered.
  private readCursor(): string | null {
    try {
      return this.storage?.getItem(storageKey(this.matchId)) ?? null;
    } catch {
      return null;
    }
  }

  private writeCursor(cursor: string): void {
    try {
      this.storage?.setItem(storageKey(this.matchId), cursor);
    } catch {
      // not stored: a reload will offer a new simulation instead
    }
  }

  private removeCursor(): void {
    try {
      this.storage?.removeItem(storageKey(this.matchId));
    } catch {
      // nothing stored
    }
  }
}
