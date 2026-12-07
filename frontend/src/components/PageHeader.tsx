import type { ReactNode } from "react";

/** The heading of a top-level page: a mode label, the title and one line of explanation. */
export function PageHeader({ eyebrow, title, id, children }: { eyebrow: string; title: string; id?: string; children?: ReactNode }) {
  return (
    <header className="page-intro">
      <p className="eyebrow">{eyebrow}</p>
      <h1 id={id} className="page-title">
        {title}
      </h1>
      {children && <p className="page-lede">{children}</p>}
    </header>
  );
}
