import { useEffect, useState } from "react";

// Hash routes keep navigation inside the page (no reloads, no server routing) and make the browser's
// back button work:
//   #/                         match list (optional ?season=&team= filters)
//   #/match/<id>               match overview
//   #/match/<id>/replay        Historical Replay of one match
//   #/live                     Simulated Live: choose a 2026 match
//   #/live/<id>                Simulated Live: one match, revealed ball by ball
// Anything else is "not found", so a mistyped link says so instead of silently showing the list.

export type Route =
  | { page: "list"; season?: number; team?: string }
  | { page: "match"; matchId: string }
  | { page: "replay"; matchId: string }
  | { page: "live_list" }
  | { page: "live"; matchId: string }
  | { page: "not_found" };

export function parseHash(hash: string): Route {
  const [path = "", query = ""] = hash.replace(/^#/, "").split("?");
  const match = /^\/match\/(\d{1,12})(\/replay)?\/?$/.exec(path);
  if (match) {
    const matchId = match[1]!;
    return match[2] ? { page: "replay", matchId } : { page: "match", matchId };
  }
  const live = /^\/live(?:\/(\d{1,12}))?\/?$/.exec(path);
  if (live) return live[1] ? { page: "live", matchId: live[1] } : { page: "live_list" };
  if (path !== "" && path !== "/") return { page: "not_found" };
  const params = new URLSearchParams(query);
  const season = Number(params.get("season"));
  const team = params.get("team") ?? undefined;
  return {
    page: "list",
    ...(Number.isInteger(season) && season > 0 ? { season } : {}),
    ...(team ? { team } : {}),
  };
}

export function routeHash(route: Route): string {
  if (route.page === "match") return `#/match/${route.matchId}`;
  if (route.page === "replay") return `#/match/${route.matchId}/replay`;
  if (route.page === "live_list") return "#/live";
  if (route.page === "live") return `#/live/${route.matchId}`;
  if (route.page === "not_found") return "#/";
  const params = new URLSearchParams();
  if (route.season) params.set("season", String(route.season));
  if (route.team) params.set("team", route.team);
  const query = params.toString();
  return query ? `#/?${query}` : "#/";
}

export function navigate(route: Route, { replace = false } = {}) {
  const hash = routeHash(route);
  if (replace) window.history.replaceState(null, "", hash);
  else window.location.hash = hash;
  if (replace) window.dispatchEvent(new HashChangeEvent("hashchange"));
}

export function useHashRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const update = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return route;
}
