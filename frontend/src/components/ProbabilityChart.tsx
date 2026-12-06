import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import { domainBalls, nearestPointIndex } from "../lib/chart";
import type { ChasePoint } from "../lib/frames";
import { formatOvers, formatProbability } from "../lib/format";

// The chasing team's win probability through the chase, drawn from the probabilities already in the
// timeline. Only revealed balls are drawn (no spoilers); the x axis is the full 20 overs from the start.

const HEIGHT = 240;
const MARGIN = { top: 12, right: 16, bottom: 36, left: 44 };
const Y_TICKS = [0, 0.25, 0.5, 0.75, 1];
const X_TICKS_OVERS = [0, 5, 10, 15, 20];

interface Props {
  points: ChasePoint[]; // revealed chase points, in timeline order
  chasingTeam: string;
}

export function ProbabilityChart({ points, chasingTeam }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null); // hovered / focused point index

  const plotW = Math.max(width - MARGIN.left - MARGIN.right, 10);
  const plotH = HEIGHT - MARGIN.top - MARGIN.bottom;
  const domainX = domainBalls(points);
  const x = (balls: number) => MARGIN.left + (balls / domainX) * plotW;
  const y = (p: number) => MARGIN.top + (1 - p) * plotH;

  const line = points.map((pt, i) => `${i ? "L" : "M"}${x(pt.legalBalls).toFixed(1)},${y(pt.probability).toFixed(1)}`).join("");
  const area = points.length
    ? `${line}L${x(points.at(-1)!.legalBalls).toFixed(1)},${y(0)}L${x(points[0]!.legalBalls).toFixed(1)},${y(0)}Z`
    : "";
  const last = points.at(-1);
  const shown = active !== null && active < points.length ? points[active]! : null;

  const onPointer = (e: PointerEvent<SVGSVGElement>) => {
    const balls = ((e.clientX - e.currentTarget.getBoundingClientRect().left - MARGIN.left) / plotW) * domainX;
    const i = nearestPointIndex(points, balls);
    setActive(i < 0 ? null : i);
  };
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (!points.length) return;
    const current = active ?? points.length - 1;
    const step = { ArrowLeft: -1, ArrowRight: 1, Home: -points.length, End: points.length }[e.key];
    if (step === undefined) return;
    e.preventDefault();
    setActive(Math.min(Math.max(current + step, 0), points.length - 1));
  };

  return (
    <div className="card chart-card">
      <div className="chart-card__head">
        <h2 className="card__title">Win probability through the chase</h2>
        <p className="muted chart-card__subtitle">
          Chance that {chasingTeam} (chasing) win, after every ball · ○ wicket
        </p>
      </div>
      <div ref={ref} className="chart" style={{ height: HEIGHT }}>
        {width > 0 && (
          <svg
            width={width}
            height={HEIGHT}
            role="img"
            aria-label={
              last
                ? `Line chart of ${chasingTeam}'s win probability over ${points.length} chase states; latest ${formatProbability(last.probability)} after ${formatOvers(last.legalBalls)} overs.`
                : "Win probability chart; the chase has not started yet."
            }
            tabIndex={points.length ? 0 : -1}
            onPointerMove={onPointer}
            onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(points.length ? points.length - 1 : null)}
            onBlur={() => setActive(null)}
            onKeyDown={onKey}
          >
            {Y_TICKS.map((t) => (
              <g key={t}>
                <line className={`chart__grid${t === 0 ? " chart__axis" : ""}`} x1={MARGIN.left} x2={MARGIN.left + plotW} y1={y(t)} y2={y(t)} />
                <text className="chart__tick" x={MARGIN.left - 8} y={y(t)} dy="0.32em" textAnchor="end">
                  {Math.round(t * 100)}%
                </text>
              </g>
            ))}
            {X_TICKS_OVERS.map((o) => (
              <text key={o} className="chart__tick" x={x(o * 6)} y={HEIGHT - MARGIN.bottom + 18} textAnchor="middle">
                {o}
              </text>
            ))}
            <text className="chart__tick" x={MARGIN.left + plotW} y={HEIGHT - 4} textAnchor="end">
              overs
            </text>

            {points.length > 0 && (
              <>
                <path className="chart__area" d={area} />
                <path className="chart__line" d={line} />
                {points.map((pt) =>
                  pt.event?.includes("W") ? (
                    <circle key={pt.seq} className="chart__wicket" cx={x(pt.legalBalls)} cy={y(pt.probability)} r={4} />
                  ) : null,
                )}
                {last && <circle className="chart__current" cx={x(last.legalBalls)} cy={y(last.probability)} r={5} />}
              </>
            )}
            {points.length === 0 && (
              <text className="chart__empty" x={MARGIN.left + plotW / 2} y={MARGIN.top + plotH / 2} textAnchor="middle">
                The graph starts when the chase begins
              </text>
            )}

            {shown && (
              <g className="chart__hover" pointerEvents="none">
                <line className="chart__crosshair" x1={x(shown.legalBalls)} x2={x(shown.legalBalls)} y1={MARGIN.top} y2={MARGIN.top + plotH} />
                <circle className="chart__current" cx={x(shown.legalBalls)} cy={y(shown.probability)} r={5} />
              </g>
            )}
          </svg>
        )}
        {shown && <Tooltip point={shown} left={x(shown.legalBalls)} width={width} />}
      </div>
      <details className="chart-table">
        <summary>Show as a table</summary>
        <div className="chart-table__scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Ball</th>
                <th scope="col">Event</th>
                <th scope="col">Score</th>
                <th scope="col">Win probability</th>
              </tr>
            </thead>
            <tbody>
              {points.map((pt) => (
                <tr key={pt.seq}>
                  <td>{pt.over === null ? "Start" : `${pt.over}.${pt.ballInOver}`}</td>
                  <td>{pt.event ?? "—"}</td>
                  <td>
                    {pt.score}/{pt.wickets}
                  </td>
                  <td>{formatProbability(pt.probability)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {points.length === 0 && <p className="muted">No chase balls yet.</p>}
        </div>
      </details>
    </div>
  );
}

function Tooltip({ point, left, width }: { point: ChasePoint; left: number; width: number }) {
  const flip = left > width - 170;
  return (
    <div className="chart__tooltip" style={flip ? { right: width - left + 10 } : { left: left + 10 }} role="status">
      <strong>{formatProbability(point.probability)}</strong>
      <span>
        {point.over === null ? "Before the first ball" : `Over ${point.over}.${point.ballInOver} · ${point.event}`}
      </span>
      <span className="muted">
        {point.score}/{point.wickets} after {formatOvers(point.legalBalls)} ov
      </span>
    </div>
  );
}

/** The element's content width, kept up to date (so SVG text stays at its real size on any screen). */
function useWidth<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry!.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}
