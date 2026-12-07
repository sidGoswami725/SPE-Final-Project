import { formatDate } from "../../lib/format";
import type { Mode } from "../../lib/matchView";

/**
 * Says which mode the page is in. Simulated Live always states that it is a historical 2026 match and
 * not a live feed; Historical Replay states the date of the match being replayed.
 */
export function ModeBadge({ mode, date, active = false }: { mode: Mode; date: string; active?: boolean }) {
  const live = mode === "live";
  return (
    <p className={`mode-badge mode-badge--${mode}${active ? " mode-badge--active" : ""}`}>
      <span className="mode-badge__dot" aria-hidden="true" />
      <span className="mode-badge__label">{live ? "Simulated Live" : "Historical Replay"}</span>
      <span className="mode-badge__note">
        {live ? `Historical 2026 match (${formatDate(date)}) · not a live feed` : `of ${formatDate(date)}`}
      </span>
    </p>
  );
}
