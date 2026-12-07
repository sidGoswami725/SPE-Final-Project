import type { ReactNode } from "react";
import { formatDate } from "../../lib/format";
import type { Mode, Sides } from "../../lib/matchView";
import { ModeBadge } from "./ModeBadge";
import { TeamName } from "./Team";

export interface Fixture {
  venue: string;
  city: string | null;
  date: string; // YYYY-MM-DD
  season: number;
}

/** Teams, venue and date, and the mode badge. Before the batting order is known the teams stay neutral. */
export function MatchHeader({
  teams,
  sides,
  mode,
  fixture,
  active = false,
  children,
}: {
  teams: [string, string];
  sides: Sides | null;
  mode: Mode;
  fixture: Fixture;
  active?: boolean;
  children?: ReactNode; // extra lines under the meta line (e.g. the toss on the overview)
}) {
  const [left, right] = sides ? [sides.battingFirst, sides.chasing] : teams;
  const place = fixture.city && !fixture.venue.includes(fixture.city) ? `${fixture.venue}, ${fixture.city}` : fixture.venue;
  return (
    <header className="match-header">
      <div className="match-header__teams">
        <h1 className="match-header__title">
          <TeamName name={left} side={sides ? "defend" : "neutral"} />
          <span className="match-header__vs">v</span>
          <TeamName name={right} side={sides ? "chase" : "neutral"} />
        </h1>
        <p className="match-header__meta">
          {place} · {formatDate(fixture.date)} · Season {fixture.season}
        </p>
        {children}
      </div>
      <ModeBadge mode={mode} date={fixture.date} active={active} />
    </header>
  );
}
