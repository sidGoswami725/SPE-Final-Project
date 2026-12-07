import { useEffect, useId, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from "react";
import { domainBalls, nearestPointIndex } from "../lib/chart";
import type { ChasePoint } from "../lib/frames";
import { formatProbability } from "../lib/format";
import { teamAbbreviation } from "../lib/teams";

// The chasing team's win probability through the chase, drawn from the probabilities the backend sent.
// Only revealed balls are drawn (no spoilers); the x axis is a full 20 overs from the start, so its length
// never hints at how long the chase will last. Shading shows who is ahead: the chasing team's colour above
// 50%, the other team's below. Hover, the arrow keys and "Show as a table" give the value at every ball.

const HEIGHT = 300;
const MARGIN = { top: 14, right: 52, bottom: 34, left: 44 };
const Y_TICKS = [0, 0.25, 0.5, 0.75, 1];
const X_TICKS_OVERS = [0, 5, 10, 15, 20];

interface Props {
  points: ChasePoint[]; // revealed chase points, in timeline order
  chasingTeam: string;
  battingFirst?: string;
}

export function ProbabilityChart({ points, chasingTeam, battingFirst }: Props) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null); // hovered / focused point index
  const clip = useId().replace(/:/g, "");

  const plotW = Math.max(width - MARGIN.left - MARGIN.right, 10);
  const plotH = HEIGHT - MARGIN.top - MARGIN.bottom;
  const domainX = domainBalls(points);
  const x = (balls: number) => MARGIN.left + (balls / domainX) * plotW;
  const y = (p: number) => MARGIN.top + (1 - p) * plotH;

  const line = points.map((pt, i) => `${i ? "L" : "M"}${x(pt.legalBalls).toFixed(1)},${y(pt.probability).toFixed(1)}`).join("");
  // the area between the line and the 50% line, coloured by the side of 50% it is on (via two clip paths)
  const area = points.length
    ? `${line}L${x(points.at(-1)!.legalBalls).toFixed(1)},${y(0.5)}L${x(points[0]!.legalBalls).toFixed(1)},${y(0.5)}Z`
    : "";
  const last = points.at(-1);
  const shown = active !== null && active < points.length ? points[active]! : null;
  const ballLabel = (pt: ChasePoint) => (pt.over === null ? null : `${pt.over}.${pt.ballInOver}`);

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

  const chaseAbbr = teamAbbreviation(chasingTeam);
  return (
    <section className="panel chart-panel" aria-labelledby={`${clip}-title`}>
      <div className="chart-panel__head">
        <div>
          <h2 id={`${clip}-title`} className="eyebrow">
            Win probability through the chase
          </h2>
          <p className="chart-panel__subtitle">Chance that {chasingTeam} (chasing) win, after every ball</p>
        </div>
        <ul className="chart-legend" aria-label="Legend">
          <li>
            <span className="legend-swatch legend-swatch--chase" aria-hidden="true" />
            {chaseAbbr} ahead
          </li>
          {battingFirst && (
            <li>
              <span className="legend-swatch legend-swatch--defend" aria-hidden="true" />
              {teamAbbreviation(battingFirst)} ahead
            </li>
          )}
          <li>
            <span className="legend-ring" aria-hidden="true" />
            Wicket
          </li>
        </ul>
      </div>
      <div ref={ref} className="chart" style={{ height: HEIGHT }}>
        {width > 0 && (
          <svg
            width={width}
            height={HEIGHT}
            role="img"
            aria-label={
              last
                ? `Line chart of ${chasingTeam}'s win probability over ${points.length} chase states; latest ${formatProbability(last.probability)} ${last.over === null ? "before the first ball" : `after ball ${last.over}.${last.ballInOver}`}.`
                : "Win probability chart; the chase has not started yet."
            }
            tabIndex={points.length ? 0 : -1}
            onPointerMove={onPointer}
            onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(points.length ? points.length - 1 : null)}
            onBlur={() => setActive(null)}
            onKeyDown={onKey}
          >
            <defs>
              <clipPath id={`${clip}-above`}>
                <rect x={MARGIN.left} y={MARGIN.top} width={plotW} height={plotH / 2} />
              </clipPath>
              <clipPath id={`${clip}-below`}>
                <rect x={MARGIN.left} y={y(0.5)} width={plotW} height={plotH / 2} />
              </clipPath>
            </defs>

            {X_TICKS_OVERS.map((o) => (
              <g key={o}>
                <line className="chart__grid chart__grid--v" x1={x(o * 6)} x2={x(o * 6)} y1={MARGIN.top} y2={MARGIN.top + plotH} />
                <text className="chart__tick" x={x(o * 6)} y={HEIGHT - MARGIN.bottom + 18} textAnchor="middle">
                  {o}
                </text>
              </g>
            ))}
            <text className="chart__tick chart__tick--unit" x={MARGIN.left + plotW} y={HEIGHT - 3} textAnchor="end">
              overs
            </text>
            {Y_TICKS.map((t) => (
              <g key={t}>
                <line
                  className={`chart__grid${t === 0.5 ? " chart__grid--mid" : ""}${t === 0 ? " chart__axis" : ""}`}
                  x1={MARGIN.left}
                  x2={MARGIN.left + plotW}
                  y1={y(t)}
                  y2={y(t)}
                />
                <text className="chart__tick" x={MARGIN.left - 8} y={y(t)} dy="0.32em" textAnchor="end">
                  {Math.round(t * 100)}%
                </text>
              </g>
            ))}

            {points.length > 0 && (
              <>
                <path className="chart__area chart__area--chase" d={area} clipPath={`url(#${clip}-above)`} />
                <path className="chart__area chart__area--defend" d={area} clipPath={`url(#${clip}-below)`} />
                <path className="chart__line" d={line} />
                {points.map((pt) =>
                  pt.event?.includes("W") ? (
                    <circle key={pt.seq} className="chart__wicket" cx={x(pt.legalBalls)} cy={y(pt.probability)} r={4.5} />
                  ) : null,
                )}
                {last && <LatestPoint cx={x(last.legalBalls)} cy={y(last.probability)} p={last.probability} right={MARGIN.left + plotW} />}
              </>
            )}
            {points.length === 0 && (
              <text className="chart__empty" x={MARGIN.left + plotW / 2} y={MARGIN.top + plotH / 2 - 14} textAnchor="middle">
                The probability line starts with the chase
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
        {shown && <Tooltip point={shown} label={ballLabel(shown)} left={x(shown.legalBalls)} width={width} />}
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
                  <td>{ballLabel(pt) ?? "Start"}</td>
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
    </section>
  );
}

/** The newest point, with its value as a direct label placed where it never covers the point. */
function LatestPoint({ cx, cy, p, right }: { cx: number; cy: number; p: number; right: number }) {
  const nearEnd = cx > right - 36; // no room to the right: label to the left of the point
  const dy = p < 0.08 ? -14 : p > 0.92 ? 16 : 0; // keep the label inside the plot at the extremes
  return (
    <g className="chart__latest">
      <circle className="chart__halo" cx={cx} cy={cy} r={10} />
      <circle className="chart__current" cx={cx} cy={cy} r={5} />
      <text className="chart__value" x={nearEnd ? cx - 12 : cx + 12} y={cy + dy} dy="0.32em" textAnchor={nearEnd ? "end" : "start"}>
        {formatProbability(p)}
      </text>
    </g>
  );
}

function Tooltip({ point, label, left, width }: { point: ChasePoint; label: string | null; left: number; width: number }) {
  const flip = left > width - 180;
  return (
    <div className="chart__tooltip" style={flip ? { right: width - left + 12 } : { left: left + 12 }} role="status">
      <strong>{formatProbability(point.probability)}</strong>
      <span>{label === null ? "Before the first ball" : `Ball ${label} · ${point.event}`}</span>
      <span className="muted">
        Score {point.score}/{point.wickets}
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
