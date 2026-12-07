// The ball-by-ball timeline: revealed entries -> display items with over.ball labels.
//
// Labels use the backend's own numbering, unchanged: `over` (counted from 0, as in the scoreboard's
// "10.2 ov") and `ball_in_over`, which ipl_core defines as the legal balls already bowled in the over + 1 and
// checks against Cricsheet's recorded `actual_delivery`. So a wide or no-ball carries the number of the legal
// ball still to come, and that ball carries the same number (10.3 wd, then 10.3), and an over the umpire let
// run to seven legal balls shows 10.7, as recorded. Nothing is counted or renumbered here.
//
// Items are built only from the entries passed in (what has been revealed). Nothing is predicted or filled in.

import type { TimelineDelivery, TimelineEntry } from "../api/types";

export interface DeliveryItem {
  kind: "delivery";
  seq: number;
  innings: number;
  label: string; // "10.3"
  legal: boolean; // false for wides and no-balls
  wicket: boolean; // a dismissal (retirements are not wickets)
  runsOffBat: number;
  probability: number | null; // P(chasing team wins) after this ball; null in the first innings
  probabilityChange: number | null; // vs the previous chase probability; null when there is none
  entry: TimelineDelivery;
}

export interface BreakItem {
  kind: "innings_break";
  seq: number;
  target: number;
}

export interface ChaseStartItem {
  kind: "chase_start";
  seq: number;
  probability: number;
}

export type TimelineItem = DeliveryItem | BreakItem | ChaseStartItem;

const NOT_WICKETS = new Set(["retired hurt", "retired not out"]);

export function isWicket(entry: TimelineDelivery): boolean {
  return entry.delivery.wickets.some((w) => !NOT_WICKETS.has(w.kind));
}

/** Display items for the revealed entries, in timeline order. */
export function timelineItems(entries: readonly TimelineEntry[]): TimelineItem[] {
  const items: TimelineItem[] = [];
  let previousProbability: number | null = null;

  for (const entry of entries) {
    if (entry.kind === "innings_break") {
      items.push({ kind: "innings_break", seq: entry.seq, target: entry.target });
      continue;
    }
    if (entry.kind === "chase_start") {
      items.push({ kind: "chase_start", seq: entry.seq, probability: entry.win_probability });
      previousProbability = entry.win_probability;
      continue;
    }
    const probability = entry.win_probability;
    items.push({
      kind: "delivery",
      seq: entry.seq,
      innings: entry.innings,
      label: `${entry.over}.${entry.ball_in_over}`,
      legal: entry.legal_ball_number !== null,
      wicket: isWicket(entry),
      runsOffBat: entry.delivery.runs_batter,
      probability,
      probabilityChange: probability !== null && previousProbability !== null ? probability - previousProbability : null,
      entry,
    });
    if (probability !== null) previousProbability = probability;
  }
  return items;
}

/** The deliveries of the over in progress: the latest delivery's over, or none after a break or chase start. */
export function currentOver(items: readonly TimelineItem[]): DeliveryItem[] {
  const last = items.at(-1);
  if (!last || last.kind !== "delivery") return [];
  const result: DeliveryItem[] = [];
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]!;
    if (item.kind !== "delivery" || item.innings !== last.innings || item.entry.over !== last.entry.over) break;
    result.unshift(item);
  }
  return result;
}

/**
 * Overs bowled after a delivery, in scoreboard notation, from the backend's `over` and `ball_in_over`.
 *
 * `ball_in_over` is the legal balls already bowled in the over + 1, so after a legal ball the over holds
 * `ball_in_over` legal balls and after a wide or no-ball it still holds `ball_in_over - 1`. An over is complete
 * after its sixth legal ball ("10.6" -> "11.0"); an over the umpire let run to seven legal balls is still one
 * over (10.7 -> "11.0"), and a five-ball over is followed by the next over's balls (3.5 -> 4.1 -> "4.1").
 * This is why overs are not derived from the innings' legal-ball count (67 legal balls is not "11.1" when one
 * over had seven).
 */
export function oversAfter(over: number, ballInOver: number, legal: boolean): string {
  const legalInOver = legal ? ballInOver : ballInOver - 1;
  return legalInOver >= 6 ? `${over + 1}.0` : `${over}.${legalInOver}`;
}

/** The overs of one innings as revealed so far: after its latest delivery, or "0.0" before its first. */
export function inningsOvers(items: readonly TimelineItem[], innings: number): string {
  for (let i = items.length - 1; i >= 0; i--) {
    const item = items[i]!;
    if (item.kind === "delivery" && item.innings === innings) {
      return oversAfter(item.entry.over, item.entry.ball_in_over, item.legal);
    }
  }
  return "0.0";
}

/** The short text on a ball chip: the backend's event label, with a dot ball shown as "•". */
export function chipText(item: DeliveryItem): string {
  return item.entry.event === "0" ? "•" : item.entry.event;
}
