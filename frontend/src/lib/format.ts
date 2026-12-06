// Display formatting only. No cricket rules or probabilities are computed here.

import type { MatchSummary } from "../api/types";

const DATE_FORMAT = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

/** "2025-06-03" -> "3 Jun 2025" (dates are calendar dates, so formatted in UTC to avoid shifting a day). */
export function formatDate(isoDate: string): string {
  const date = new Date(`${isoDate}T00:00:00Z`);
  return Number.isNaN(date.getTime()) ? isoDate : DATE_FORMAT.format(date);
}

/** The recorded result from the backend's winner and margin, e.g. "Punjab Kings won by 5 wickets". */
export function formatResult(match: Pick<MatchSummary, "winner" | "win_by">): string | null {
  if (!match.winner) return null;
  const { runs, wickets } = match.win_by;
  if (runs !== undefined) return `${match.winner} won by ${runs} run${runs === 1 ? "" : "s"}`;
  if (wickets !== undefined) return `${match.winner} won by ${wickets} wicket${wickets === 1 ? "" : "s"}`;
  return `${match.winner} won`;
}

/** Legal balls -> cricket overs notation: 15 -> "2.3". */
export function formatOvers(legalBalls: number): string {
  const balls = Math.max(0, legalBalls);
  return `${Math.floor(balls / 6)}.${balls % 6}`;
}

export function formatRate(rate: number | null | undefined): string {
  return rate === null || rate === undefined || !Number.isFinite(rate) ? "—" : rate.toFixed(2);
}

/** 0.4567 -> "46%"; keeps "<1%" / ">99%" for extreme but undecided values so 0% / 100% mean decided. */
export function formatProbability(p: number): string {
  if (p === 0 || p === 1) return `${Math.round(p * 100)}%`;
  const pct = p * 100;
  if (pct < 1) return "<1%";
  if (pct > 99) return ">99%";
  return `${Math.round(pct)}%`;
}

const EXTRAS_NAMES: Record<string, string> = {
  wides: "wide",
  noballs: "no-ball",
  byes: "bye",
  legbyes: "leg-bye",
  penalty: "penalty",
};

/** {"noballs": 1, "byes": 4} -> ["1 no-ball", "4 byes"]. */
export function describeExtras(extras: Record<string, number>): string[] {
  return Object.entries(extras).map(([kind, runs]) => {
    const name = EXTRAS_NAMES[kind] ?? kind;
    const plural = runs === 1 || name === "penalty" ? name : `${name}s`;
    return `${runs} ${plural}`;
  });
}
