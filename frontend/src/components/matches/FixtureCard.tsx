import type { ReactNode } from "react";
import { dateParts } from "../../lib/matchList";
import type { Sides } from "../../lib/matchView";
import { TeamName } from "../match/Team";

// One match in a list, for both modes: a date block, the two teams and the venue, and a mode-specific
// footer (Historical Replay: target and result; Simulated Live: the start action, no result). Before the
// batting order is known (Simulated Live) the teams are shown alphabetically, without role colours.

export interface FixtureCardProps {
  href: string;
  date: string;
  venue: string;
  city: string | null;
  teams: [string, string];
  sides: Sides | null;
  footer: ReactNode;
}

export function FixtureCard({ href, date, venue, city, teams, sides, footer }: FixtureCardProps) {
  const { day, month } = dateParts(date);
  const [first, second] = sides ? [sides.battingFirst, sides.chasing] : teams;
  const place = city && !venue.includes(city) ? `${venue}, ${city}` : venue;
  return (
    <a className="fixture" href={href}>
      <span className="fixture__date" aria-hidden="true">
        <span className="fixture__day">{day}</span>
        <span className="fixture__month">{month}</span>
      </span>
      <span className="fixture__body">
        <span className="fixture__teams">
          <TeamName name={first} side={sides ? "defend" : "neutral"} size="sm" />
          <TeamName name={second} side={sides ? "chase" : "neutral"} size="sm" />
        </span>
        <span className="fixture__venue" title={place}>
          {place}
        </span>
      </span>
      <span className="fixture__footer">{footer}</span>
    </a>
  );
}

/** A month heading followed by its fixtures. */
export function FixtureGroup({ label, count, children }: { label: string; count: number; children: ReactNode }) {
  return (
    <section className="fixture-group" aria-label={label}>
      <h2 className="fixture-group__title">
        {label}
        <span className="fixture-group__count">
          {count} {count === 1 ? "match" : "matches"}
        </span>
      </h2>
      <ul className="fixture-grid">{children}</ul>
    </section>
  );
}
