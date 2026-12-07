/** Shown wherever Simulated Live is offered: what it is, and that it is not a live feed. */
export function LiveDisclaimer() {
  return (
    <p className="live-disclaimer">
      <span className="live-disclaimer__dot" aria-hidden="true" />
      <span>
        <strong>Historical 2026 matches · not a live feed.</strong> Every simulation replays a completed match from
        historical records.
      </span>
    </p>
  );
}
