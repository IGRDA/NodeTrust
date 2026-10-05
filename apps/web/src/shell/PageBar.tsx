import type { ReactNode } from "react";

interface PageBarProps {
  readonly section: string;
  readonly title: string;
  /** Render the title as the page's h1 when the screen has no larger heading of its own. */
  readonly titleIsHeading?: boolean;
  readonly children?: ReactNode;
}

/** The breadcrumb header every redesigned screen starts with. */
export function PageBar({ section, title, titleIsHeading = false, children }: PageBarProps) {
  return (
    <header className="page-bar">
      <span className="crumb">{section}</span>
      <span className="sep" aria-hidden="true">/</span>
      {titleIsHeading ? (
        <h1 className="page-bar-title">{title}</h1>
      ) : (
        <strong className="page-bar-title">{title}</strong>
      )}
      {children === undefined ? null : <div className="page-bar-aside">{children}</div>}
    </header>
  );
}
