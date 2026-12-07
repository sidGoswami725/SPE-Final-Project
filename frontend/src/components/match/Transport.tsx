import type { ReactNode } from "react";

/**
 * The controls bar shared by both modes: below the match view on wide screens, pinned to the bottom of the
 * screen on phones (with safe-area padding; the page reserves space for it). Each mode supplies its controls.
 */
export function Transport({ label, status, children }: { label: string; status?: ReactNode; children: ReactNode }) {
  return (
    <div className="transport" role="group" aria-label={label}>
      <div className="transport__inner">
        {children}
        {status && <div className="transport__status">{status}</div>}
      </div>
    </div>
  );
}
