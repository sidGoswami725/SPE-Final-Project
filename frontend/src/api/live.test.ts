import { afterEach, describe, expect, it, vi } from "vitest";
import { live1527674 as live } from "../test/fixtures";
import { ApiError } from "./client";
import { advanceLive, getLiveState, listLiveMatches, startLive } from "./live";

const CURSOR = live.steps[3]!.cursor; // a real token: base64url payload, a dot, base64url signature

function stubFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

const callOf = (fetchMock: ReturnType<typeof stubFetch>) => {
  const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
  return { url, init };
};

afterEach(() => vi.unstubAllGlobals());

describe("Simulated Live API client", () => {
  it("lists the matches", async () => {
    const fetchMock = stubFetch(200, live.list);
    await expect(listLiveMatches()).resolves.toEqual(live.list);
    const { url, init } = callOf(fetchMock);
    expect(url).toBe("/api/simulated-live/matches");
    expect(init.method).toBeUndefined();
  });

  it("starts a session with a bodiless POST", async () => {
    const fetchMock = stubFetch(200, live.start);
    await expect(startLive("1527674")).resolves.toEqual(live.start);
    const { url, init } = callOf(fetchMock);
    expect(url).toBe("/api/simulated-live/1527674/start");
    expect(init.method).toBe("POST");
    expect(init.body).toBeUndefined();
  });

  it("advances with the cursor in the JSON body, byte for byte", async () => {
    const fetchMock = stubFetch(200, live.steps[4]);
    await advanceLive("1527674", CURSOR);
    const { url, init } = callOf(fetchMock);
    expect(url).toBe("/api/simulated-live/1527674/advance");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ cursor: CURSOR });
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });

  it("reads the state with the cursor as a query parameter that decodes to the same string", async () => {
    const fetchMock = stubFetch(200, live.states["156"]);
    await getLiveState("1527674", CURSOR);
    const { url, init } = callOf(fetchMock);
    const parsed = new URL(url, "http://localhost");
    expect(parsed.pathname).toBe("/api/simulated-live/1527674/state");
    expect(parsed.searchParams.get("cursor")).toBe(CURSOR);
    expect(init.method).toBeUndefined();
  });

  it("escapes the match id in the path", async () => {
    const fetchMock = stubFetch(200, live.start);
    await startLive("a/b?c");
    expect(callOf(fetchMock).url).toBe("/api/simulated-live/a%2Fb%3Fc/start");
  });

  it.each([
    ["advance_finished", 409],
    ["advance_tampered", 400],
    ["advance_other_match", 400],
    ["advance_malformed", 422],
    ["start_unknown", 404],
  ])("turns the captured %s error into an ApiError with status %i and the server's message", async (name, status) => {
    const captured = live.errors[name]!;
    expect(captured.status).toBe(status);
    stubFetch(captured.status, captured.body);
    const error = await advanceLive("1527674", CURSOR).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(status);
    expect((error as ApiError).message.length).toBeGreaterThan(0);
  });

  it("reports an unreachable backend as status 0", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    const error = await advanceLive("1527674", CURSOR).catch((e: unknown) => e);
    expect((error as ApiError).status).toBe(0);
  });

  it("lets an abort through unchanged", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new DOMException("aborted", "AbortError"))));
    const error = await advanceLive("1527674", CURSOR).catch((e: unknown) => e);
    expect((error as Error).name).toBe("AbortError");
  });
});
