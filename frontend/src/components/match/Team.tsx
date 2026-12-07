import { teamAbbreviation } from "../../lib/teams";

// Team colours mean a role, not a franchise: orange = batted first, blue = chasing. "neutral" is used while
// the batting order is not yet known (Simulated Live, before the first ball).
export type Side = "defend" | "chase" | "neutral";

export function TeamBadge({ name, side, size = "md" }: { name: string; side: Side; size?: "sm" | "md" | "lg" }) {
  return (
    <span className={`team-badge team-badge--${side} team-badge--${size}`} title={name} aria-hidden="true">
      {teamAbbreviation(name)}
    </span>
  );
}

/** Badge + full name; the name carries the meaning, the badge is decoration for screen readers. */
export function TeamName({ name, side, size }: { name: string; side: Side; size?: "sm" | "md" | "lg" }) {
  return (
    <span className="team-name">
      <TeamBadge name={name} side={side} size={size} />
      <span className="team-name__text">{name}</span>
    </span>
  );
}
