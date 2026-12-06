import type { ChasePoint } from "./frames";

/** A T20 innings: the chart's x domain, so the axis never hints at how long the chase will last. */
export const FULL_INNINGS_BALLS = 120;

/** The x domain in legal balls: a full innings, widened only if the data ever runs past it. */
export function domainBalls(points: readonly ChasePoint[]): number {
  return Math.max(FULL_INNINGS_BALLS, points.at(-1)?.legalBalls ?? 0);
}

/**
 * Index of the point nearest to `balls` on the x axis, or -1 when there are none. Wides and no-balls
 * share a legal-ball position with the ball before them; a tie resolves to the later delivery.
 */
export function nearestPointIndex(points: readonly ChasePoint[], balls: number): number {
  let best = -1;
  points.forEach((pt, i) => {
    if (best < 0 || Math.abs(pt.legalBalls - balls) <= Math.abs(points[best]!.legalBalls - balls)) best = i;
  });
  return best;
}
