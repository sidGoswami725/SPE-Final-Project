import { chipText, currentOver, type DeliveryItem, type TimelineItem } from "../../lib/deliveries";
import { describeExtras, formatProbability } from "../../lib/format";
import type { Sides } from "../../lib/matchView";
import { teamAbbreviation } from "../../lib/teams";

// Ball by ball, newest first: the over in progress as chips, then the revealed deliveries with the innings
// break and the chase start as dividers. Only the items passed in (revealed entries) are shown.

export function DeliveryTimeline({ items, sides }: { items: TimelineItem[]; sides: Sides | null }) {
  const over = currentOver(items);
  const rows = items.slice().reverse(); // every revealed entry (a whole match is about 250 rows), newest first
  const lastOver = over[0];
  return (
    <section className="panel timeline" aria-labelledby="timeline-title">
      <div className="timeline__over">
        <h2 className="eyebrow">
          {lastOver
            ? `This over · ${ordinal(lastOver.entry.over + 1)} over, ${ordinal(lastOver.innings)} innings`
            : "This over"}
        </h2>
        {over.length ? (
          <ol className="over-strip" aria-label="Deliveries in this over">
            {over.map((item) => (
              <li key={item.seq}>
                <BallChip item={item} />
              </li>
            ))}
          </ol>
        ) : (
          <p className="timeline__empty">{items.length ? "A new over starts with the next ball." : "No ball bowled yet."}</p>
        )}
      </div>
      <h2 id="timeline-title" className="eyebrow timeline__title">
        Ball by ball
      </h2>
      {rows.length ? (
        <ol className="timeline__list">
          {rows.map((item) =>
            item.kind === "delivery" ? (
              <DeliveryRow key={item.seq} item={item} />
            ) : item.kind === "innings_break" ? (
              <li key={item.seq} className="timeline__divider">
                <span>Innings break</span>
                <span>
                  {sides ? `${teamAbbreviation(sides.chasing)} need ` : "Target "}
                  <strong>{item.target}</strong>
                  {sides ? " to win" : ""}
                </span>
              </li>
            ) : (
              <li key={item.seq} className="timeline__divider timeline__divider--chase">
                <span>Chase begins</span>
                <span>
                  {sides ? `${teamAbbreviation(sides.chasing)} ` : ""}
                  <strong>{formatProbability(item.probability)}</strong> to win
                </span>
              </li>
            ),
          )}
        </ol>
      ) : (
        <p className="timeline__empty">Deliveries appear here as they are bowled.</p>
      )}
    </section>
  );
}

/** 1 -> "1st", 14 -> "14th" (the over in progress, counted from 1 as spoken). */
export function ordinal(n: number): string {
  const teen = n % 100 >= 11 && n % 100 <= 13;
  const suffix = teen ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
  return `${n}${suffix}`;
}

export function BallChip({ item }: { item: DeliveryItem }) {
  const tone = item.wicket
    ? "wicket"
    : item.runsOffBat === 6
      ? "six"
      : item.runsOffBat === 4
        ? "four"
        : !item.legal || Object.keys(item.entry.delivery.extras).length
          ? "extra"
          : item.entry.delivery.runs_total === 0
            ? "dot"
            : "run";
  return (
    <span className={`ball-chip ball-chip--${tone}`} title={`${item.label}: ${item.entry.event}`}>
      {chipText(item)}
    </span>
  );
}

function DeliveryRow({ item }: { item: DeliveryItem }) {
  const { entry } = item;
  const d = entry.delivery;
  const extras = describeExtras(d.extras);
  const change = item.probabilityChange === null ? null : Math.round(item.probabilityChange * 100);
  return (
    <li className={`timeline__row${item.wicket ? " timeline__row--wicket" : ""}`}>
      <span className="timeline__label">
        {item.label}
        {!item.legal && <span className="timeline__extra-tag">extra</span>}
      </span>
      <BallChip item={item} />
      <div className="timeline__detail">
        <p className="timeline__players">
          {entry.bowler} <span className="muted">to</span> {entry.batter}
        </p>
        <p className="timeline__desc">
          {d.runs_total} run{d.runs_total === 1 ? "" : "s"}
          {extras.length ? ` · ${extras.join(", ")}` : ""}
          {" · "}
          <span className="tabular">
            {entry.score}/{entry.wickets}
          </span>
        </p>
        {d.wickets.map((w, i) => (
          <p key={i} className="timeline__wicket">
            {w.player_out} — {w.kind}
            {w.fielders.length ? ` (${w.fielders.join(", ")})` : ""}
          </p>
        ))}
      </div>
      {change !== null && (
        <span
          className={`timeline__delta${change > 0 ? " timeline__delta--up" : change < 0 ? " timeline__delta--down" : ""}`}
          title="Change in the chasing team's win probability"
        >
          {change > 0 ? "+" : change < 0 ? "−" : "±"}
          {Math.abs(change)}
        </span>
      )}
    </li>
  );
}
